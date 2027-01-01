import asyncio
import io
import json
import os
import re
import time
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.types import BufferedInputFile
from aiogram.filters import CommandStart, Command
from ai_expert import get_tender_full_info, ask_ai, extract_text_from_bytes, generate_docs_docx, OPENROUTER_API_KEY

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
OWNER_LOGIN = "AM"
OWNER_CODE = os.getenv("OWNER_CODE", "11334466")

SISTER_LOGIN = "LM"
SISTER_CODE = os.getenv("SISTER_CODE", "492751")

SESSION_TIMEOUT_SEC = 20 * 60

bot = Bot(token=TELEGRAM_TOKEN)
dp = Dispatcher()

LAST_CONTEXT = dict()
TEST_MODE_USERS = set()
AUTH_FILE = "auth_sessions.json"

def load_sessions() -> dict:
    if os.path.exists(AUTH_FILE):
        try:
            with open(AUTH_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return dict()

def save_sessions(data: dict):
    try:
        with open(AUTH_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception:
        pass

SESSIONS = load_sessions()

def check_and_touch_session(user_id: int) -> tuple[bool, str]:
    uid_key = str(user_id)
    sess = SESSIONS.get(uid_key)
    if not sess:
        return False, "unauthorized"

    now = time.time()
    if now - sess.get("last_active", 0) > SESSION_TIMEOUT_SEC:
        del SESSIONS[uid_key]
        save_sessions(SESSIONS)
        return False, "expired"

    sess["last_active"] = now
    save_sessions(SESSIONS)
    return True, sess.get("role", "user")

async def try_login_with_credentials(message: types.Message, raw_creds: str) -> bool:
    parts = raw_creds.strip().split()
    if len(parts) != 2:
        return False

    login_in = parts[0].upper()
    code_in = parts[1].strip()
    user_id = message.from_user.id
    user_name = message.from_user.full_name or str(user_id)
    now = time.time()

    role = None
    role_label = ""
    if login_in == OWNER_LOGIN and code_in == OWNER_CODE:
        role = "owner"
        role_label = "AM (Владелец)"
    elif login_in == SISTER_LOGIN and code_in == SISTER_CODE:
        role = "sister"
        role_label = "LM (Сестра)"

    if not role:
        return False

    SESSIONS[str(user_id)] = {"role": role, "last_active": now}
    save_sessions(SESSIONS)

    if role == "sister":
        for uid_str, s_info in list(SESSIONS.items()):
            if s_info.get("role") == "owner" and uid_str != str(user_id):
                try:
                    await bot.send_message(int(uid_str), f"🔔 Сестра ({user_name}) вошла под логином LM.")
                except Exception:
                    pass

    engine_status = "Claude Sonnet 4 (Pro)" if (OPENROUTER_API_KEY and user_id not in TEST_MODE_USERS) else "Бесплатный Groq (Тест-режим)"
    await message.answer(
        f"✅ Доступ открыт! Профиль: {role_label}\n"
        f"🧠 Движок: {engine_status}\n"
        f"⏱ Сессия активна 20 минут бездействия.\n\n"
        f"• Скиньте ссылку на тендер с Prozorro или его номер (UA-...) — сделаю полный разбор.\n"
        f"• Напишите «сделай справки» — сформирую индивидуальный Word-файл (.docx) со всеми справками под этого заказчика + чек-лист сканов.\n"
        f"• Киньте ваш собранный .zip архив с подписью «проверь пакет» — проверю перед подачей, чтобы не отклонили.\n"
        f"• Переключение движка: /test (бесплатно) или /pro (Claude Sonnet 4)."
    )
    return True

async def ensure_active(message: types.Message) -> bool:
    ok, reason = check_and_touch_session(message.from_user.id)
    if ok:
        return True
    if reason == "expired":
        await message.answer("💤 Бот перешёл в пассивный режим (прошло > 20 минут).\n\n🔑 Введите логин и пароль (например: AM 11334466):")
    else:
        await message.answer("🔒 Доступ закрыт. Введите логин и пароль (например: AM 11334466):")
    return False

@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    parts = message.text.split(maxsplit=1)
    creds = parts[1].strip() if len(parts) > 1 else ""
    if creds:
        if await try_login_with_credentials(message, creds):
            return
        await message.answer("❌ Неверный логин или пароль. Формат: /start AM 11334466")
        return

    ok, _ = check_and_touch_session(message.from_user.id)
    if ok:
        await message.answer("✅ Сессия активна! Скиньте ссылку на тендер или документ.")
    else:
        await message.answer("🔒 Это закрытый рабочий бот.\n\n🔑 Введите ваш логин и пароль (например: /start AM 11334466):")

@dp.message(Command("test"))
async def cmd_test_mode(message: types.Message):
    if not await ensure_active(message):
        return
    TEST_MODE_USERS.add(message.from_user.id)
    await message.answer("🧪 Включён **бесплатный тестовый режим** (Groq). Баланс Claude не расходуется.")

@dp.message(Command("pro"))
async def cmd_pro_mode(message: types.Message):
    if not await ensure_active(message):
        return
    TEST_MODE_USERS.discard(message.from_user.id)
    if OPENROUTER_API_KEY:
        await message.answer("💎 Включён **боевой режим юриста (Claude Sonnet 4)**.")
    else:
        await message.answer("⚠️ Ключ OPENROUTER_API_KEY ещё не добавлен на Render, поэтому бот пока работает на бесплатном Groq.")
@dp.message(F.text.regexp(r"(?i)^(AM|LM)\s+\d{6,8}$"))
async def handle_direct_login(message: types.Message):
    if await try_login_with_credentials(message, message.text):
        return
    await message.answer("❌ Неверный логин или пароль.")

@dp.message(F.document)
async def analyze_uploaded_doc(message: types.Message):
    if not await ensure_active(message):
        return
    doc = message.document
    fname = doc.file_name or ""
    if not fname.lower().endswith((".pdf", ".docx", ".zip")):
        await message.reply("⚠️ Отправьте .pdf, .docx или .zip архив.")
        return

    is_test = message.from_user.id in TEST_MODE_USERS
    caption_low = (message.caption or "").lower()
    is_audit = any(w in caption_low for w in ("провер", "перевір", "аудит", "перед подач"))

    wait_msg = await message.reply("🕵️ Провожу юридический аудит вашего архива перед подачей..." if is_audit else f"📄 Читаю {fname}...")
    buf = io.BytesIO()
    await bot.download(doc, destination=buf)
    text = await asyncio.to_thread(extract_text_from_bytes, buf.getvalue(), fname)
    if not text.strip():
        await wait_msg.edit_text("❌ Не удалось извлечь текст (возможно, скан).")
        return

    if is_audit:
        saved_tender = LAST_CONTEXT.get(message.from_user.id, "")
        audit_sys = "Ти — суворий тендерний аудитор України (Постанова КМУ № 1178). Перевір пакет документів учасника на наявність підстав для відхилення."
        audit_prompt = (
            f"ВИМОГИ ТЕНДЕРА ЗАМОВНИКА:\n{saved_tender[:22000]}\n\n"
            f"ДОКУМЕНТИ, ЯКІ ПІДГОТУВАВ УЧАСНИК ({fname}):\n{text[:22000]}\n\n"
            f"Зроби жорсткий аудит перед подачею:\n"
            f"1. ✅ Що вже є і оформлено правильно.\n"
            f"2. ❌ Чого НЕ ВИСТАЧАЄ або де є помилки (за що тендерний комітет відхилить за п. 44 Постанови №1178).\n"
            f"3. 🎯 Вердикт: можна подавати чи треба доробити."
        )
        analysis = await ask_ai(audit_prompt, test_mode=is_test, sys_override=audit_sys)
        header = f"🕵️ АУДИТ ПАКЕТА: {fname}\n\n"
    else:
        ctx = f"Файл: {fname}\nКомментарий: {message.caption or ''}\n\n{text[:35000]}"
        LAST_CONTEXT[message.from_user.id] = ctx
        analysis = await ask_ai(ctx, test_mode=is_test)
        header = f"📌 Файл: {fname}\n\n"

    await wait_msg.delete()
    clean = header + analysis.replace("**", "")
    for i in range(0, len(clean), 4000):
        await message.answer(clean[i:i+4000])

@dp.message(F.text.regexp(r"(?is).*(справк|довідк|пакет документ|сгенерируй|згенеруй|/docs)"))
async def handle_generate_docs(message: types.Message):
    if not await ensure_active(message):
        return
    saved = LAST_CONTEXT.get(message.from_user.id, "")
    if not saved:
        await message.reply("⚠️ Сначала скиньте ссылку на тендер или его файлы, чтобы я знал, под какого заказчика делать справки.")
        return
    is_test = message.from_user.id in TEST_MODE_USERS
    wait_msg = await message.reply("📝 Изучаю все приложения ТД и формирую полный пакет справок в Word (.docx)...")
    try:
        docx_bytes = await generate_docs_docx(saved, message.text, test_mode=is_test)
        file_obj = BufferedInputFile(docx_bytes, filename="Paket_Dokumentiv_Prozorro_1178.docx")
        await wait_msg.delete()
        await message.answer_document(
            file_obj,
            caption="✅ Индивидуальный пакет справок по требованиям ТД + чек-лист сканов в конце файла. Проверьте реквизиты и подпишите КЭП."
        )
    except Exception as e:
        await wait_msg.edit_text(f"❌ Ошибка генерации документа: {e}")

@dp.message(F.text.regexp(r"(?is).*(https?://|UA-\d{4}-\d{2}-\d{2}|[a-f0-9]{32})"))
async def analyze_tender_link(message: types.Message):
    if not await ensure_active(message):
        return
    if "/search/" in message.text:
        await message.reply("⚠️ Это ссылка на поиск. Откройте конкретный тендер и киньте ссылку сюда.")
        return
    url_match = re.search(r"(https?://\S+|UA-\d{4}-\d{2}-\d{2}-\d+-[a-zа-яё0-9]+|[a-f0-9]{32})", message.text, re.IGNORECASE)
    if not url_match:
        return
    is_test = message.from_user.id in TEST_MODE_USERS
    wait_msg = await message.reply("⏳ Открываю тендер, вычитываю все приложения и ищу поставщиков...")
    ctx = await asyncio.to_thread(get_tender_full_info, url_match.group(1))
    if not ctx or ctx.startswith("ОШИБКА"):
        await wait_msg.edit_text(f"❌ {ctx}")
        return
    LAST_CONTEXT[message.from_user.id] = ctx

    m_num = re.search(r"^Номер тендера:\s*(.+)$", ctx, re.M)
    m_title = re.search(r"^Назва:\s*(.+)$", ctx, re.M)
    t_num = m_num.group(1).strip() if m_num else ""
    t_title = m_title.group(1).strip() if m_title else ""

    analysis = await ask_ai(ctx, test_mode=is_test)
    await wait_msg.delete()

    body = re.sub(r"^.*?1\.\s*💰", "1. 💰", analysis.replace("**", ""), flags=re.S).strip()
    header = f"📌 {t_title}\n🔢 {t_num}\n\n" if (t_title or t_num) else ""
    clean = header + body

    for i in range(0, len(clean), 4000):
        await message.answer(clean[i:i+4000])

@dp.message(F.text)
async def handle_followup_chat(message: types.Message):
    if not await ensure_active(message):
        return
    saved = LAST_CONTEXT.get(message.from_user.id, "")
    wait_msg = await message.reply("💬 Считаю и проверяю по тендеру...")
    if saved:
        prompt = (
            f"КОНТЕКСТ ТЕНДЕРА:\n{saved[:20000]}\n\nСООБЩЕНИЕ ПОЛЬЗОВАТЕЛЯ:\n{message.text}\n\n"
            f"Ответь максимально коротко. Если указана закупочная цена — посчитай себестоимость, бюджет, чистую маржу в грн и % и скажи, выгодно ли."
        )
    else:
        prompt = f"Вопрос: {message.text}\nОтветь коротко как тендерный специалист по Prozorro (Украина). Напомни, что можно скинуть ссылку или файл ТД."
    reply_text = await ask_ai(prompt, test_mode=True)
    await wait_msg.delete()
    clean = reply_text.replace("**", "")
    for i in range(0, len(clean), 4000):
        await message.answer(clean[i:i+4000])

async def start_web_server():
    app = web.Application()
    app.router.add_get("/", lambda r: web.Response(text="OK"))
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "10000"))).start()

async def main():
    await start_web_server()
    print("Бот-аналитик Prozorro запущен (Claude Sonnet 4 + Бесплатный тест-режим Groq)!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
