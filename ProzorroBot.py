import asyncio
import io
import json
import logging
import os
import re
import time
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.types import BufferedInputFile
from aiogram.filters import CommandStart, Command
from ai_expert import (
    get_tender_full_info,
    ask_ai,
    extract_text_from_bytes,
    generate_docs_pdf,
    check_document_readiness,
    COMPANY_PROFILE,
    PROZORRO_LEGAL_CODE,
)

logger = logging.getLogger(__name__)

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
OWNER_LOGIN = "AM"
OWNER_CODE = os.getenv("OWNER_CODE", "11334466")

SISTER_LOGIN = "LM"
SISTER_CODE = os.getenv("SISTER_CODE", "492751")

SESSION_TIMEOUT_SEC = 20 * 60

bot = Bot(token=TELEGRAM_TOKEN)
dp = Dispatcher()

LAST_CONTEXT = dict()
PENDING_DOCS = dict()
FAILED_ATTEMPTS = dict()
BANNED_USERS = set()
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
    if user_id in BANNED_USERS:
        return False, "banned"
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
async def register_failed_attempt(message: types.Message):
    uid = message.from_user.id
    FAILED_ATTEMPTS[uid] = FAILED_ATTEMPTS.get(uid, 0) + 1
    if FAILED_ATTEMPTS[uid] >= 5:
        BANNED_USERS.add(uid)
        uname = f"@{message.from_user.username}" if message.from_user.username else message.from_user.full_name
        for uid_str, s_info in list(SESSIONS.items()):
            if s_info.get("role") == "owner":
                try:
                    await bot.send_message(int(uid_str), f"🚨 Попытка взлома! Заблокирован чужой аккаунт: {uname} (ID: {uid})")
                except Exception:
                    pass
        await message.answer("⛔ Доступ заблокирован за превышение попыток входа.")
    else:
        left = 5 - FAILED_ATTEMPTS[uid]
        await message.answer(f"❌ Неверный логин или пароль. Осталось попыток: {left}.")

async def try_login_with_credentials(message: types.Message, raw_creds: str) -> bool:
    uid = message.from_user.id
    if uid in BANNED_USERS:
        return False

    parts = raw_creds.strip().split()
    if len(parts) != 2:
        return False

    login_in = parts[0].upper()
    code_in = parts[1].strip()
    user_name = message.from_user.full_name or str(uid)
    now = time.time()

    role = None
    role_label = ""
    if OWNER_CODE and login_in == OWNER_LOGIN and code_in == OWNER_CODE:
        role = "owner"
        role_label = "AM (Владелец)"
    elif SISTER_CODE and login_in == SISTER_LOGIN and code_in == SISTER_CODE:
        role = "sister"
        role_label = "LM (Сестра)"

    if not role:
        return False

    FAILED_ATTEMPTS.pop(uid, None)
    SESSIONS[str(uid)] = {"role": role, "last_active": now}
    save_sessions(SESSIONS)

    if role == "sister":
        for uid_str, s_info in list(SESSIONS.items()):
            if s_info.get("role") == "owner" and uid_str != str(uid):
                try:
                    await bot.send_message(int(uid_str), f"🔔 Сестра ({user_name}) вошла под логином LM.")
                except Exception:
                    pass

    await message.answer(
        f"✅ Доступ открыт! Профиль: {role_label}\n"
        f"🏢 Реквизиты в базе: ФОП Мартова Лана Юріївна (проверить: /profile)\n"
        f"⚖️ Режим: Тендерный юрист Prozorro (Claude Sonnet 5.6)\n"
        f"⏱ Сессия активна 20 минут бездействия.\n\n"
        f"• Скиньте ссылку на тендер с Prozorro или его номер (UA-...) — сделаю разбор и найду ловушки.\n"
        f"• Напишите «сделай справки» — пришлю готовый PDF-файл (.pdf) со всеми формами + карту подачи.\n"
        f"• Команды юриста (файлами .pdf): «напиши вимогу», «обоснуй анц», «документы победителя».\n"
        f"• Киньте ваш .zip архив с подписью «проверь пакет» — проверю перед подачей."
    )
    return True

async def ensure_active(message: types.Message) -> bool:
    ok, reason = check_and_touch_session(message.from_user.id)
    if ok:
        return True
    if reason == "banned":
        return False
    if reason == "expired":
        await message.answer("💤 Бот перешёл в пассивный режим (прошло > 20 минут).\n\n🔑 Введите ваш логин и пароль:")
    else:
        await message.answer("🔒 Доступ закрыт. Введите ваш логин и пароль:")
    return False

@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    if message.from_user.id in BANNED_USERS:
        return
    parts = message.text.split(maxsplit=1)
    creds = parts[1].strip() if len(parts) > 1 else ""
    if creds:
        if await try_login_with_credentials(message, creds):
            return
        await register_failed_attempt(message)
        return

    ok, _ = check_and_touch_session(message.from_user.id)
    if ok:
        await message.answer("✅ Сессия активна! Скиньте ссылку на тендер, документ или задайте вопрос.")
    else:
        await message.answer("🔒 Закрытый рабочий бот. Введите логин и пароль:")

@dp.message(Command("profile"))
async def cmd_show_profile(message: types.Message):
    if not await ensure_active(message):
        return
    await message.answer(f"🏢 Вшитые реквизиты компании:\n{COMPANY_PROFILE}")

@dp.message(F.text.regexp(r"(?i)^[A-Z]{2}\s+\d{4,10}$"))
async def handle_direct_login(message: types.Message):
    if message.from_user.id in BANNED_USERS:
        return
    if await try_login_with_credentials(message, message.text):
        return
    await register_failed_attempt(message)
@dp.message(F.document)
async def analyze_uploaded_doc(message: types.Message):
    if not await ensure_active(message):
        return
    doc = message.document
    fname = doc.file_name or ""
    if not fname.lower().endswith((".pdf", ".docx", ".zip", ".txt")):
        await message.reply("⚠️ Отправьте .docx, .pdf, .txt или .zip архив.")
        return

    caption_low = (message.caption or "").lower()
    is_audit = any(w in caption_low for w in ("провер", "перевір", "аудит", "перед подач"))

    wait_msg = await message.reply("🕵️ Провожу юридический аудит архива перед подачей..." if is_audit else f"📄 Читаю {fname}...")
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
            f"Зроби жорсткий аудит перед подачею (близько 20 рядків по пунктах):\n"
            f"1. ✅ Що вже є і оформлено правильно.\n"
            f"2. ❌ Чого НЕ ВИСТАЧАЄ або де є помилки (за що тендерний комітет відхилить за п. 44 Постанови №1178).\n"
            f"3. 🎯 Вердикт: можна подавати чи треба доробити."
        )
        analysis = await ask_ai(audit_prompt, sys_override=audit_sys)
        header = f"🕵️ АУДИТ ПАКЕТА: {fname}\n\n"
    else:
        ctx = f"Файл: {fname}\nКомментарий: {message.caption or ''}\n\n{text[:35000]}"
        LAST_CONTEXT[message.from_user.id] = ctx
        PENDING_DOCS.pop(message.from_user.id, None)
        analysis = await ask_ai(ctx)
        header = f"📌 Файл: {fname}\n\n"

    await wait_msg.delete()
    clean = header + analysis.replace("**", "")
    for i in range(0, len(clean), 4000):
        await message.answer(clean[i:i+4000])

def _format_document_questions(readiness: dict) -> str:
    parts = ["⚖️ Перед подготовкой полного пакета уточню данные:"]
    questions = readiness.get("questions", [])
    if questions:
        parts.append("\n❓ Вопросы:")
        parts.extend(f"{idx}. {question}" for idx, question in enumerate(questions, 1))
    warnings = readiness.get("warnings", [])
    if warnings:
        parts.append("\n⚠️ Предупреждения юриста:")
        parts.extend(f"• {warning}" for warning in warnings)
    parts.append(
        "\nОтветьте на вопросы одним или несколькими сообщениями. "
        "Чтобы продолжить без уточнений, напишите «формируй файл»."
    )
    return "\n".join(parts)

async def _generate_and_send_docs(
    message: types.Message,
    tender_context: str,
    user_details: str,
    mode: str,
    out_name: str,
    warnings: list | None = None,
):
    status_text = {
        "demand": "⚖️ Готовлю требование по тендерной документации...",
        "anc": "📉 Готовлю обоснование аномально низкой цены...",
        "winner": "🏆 Собираю полный пакет документов победителя...",
        "full": "📝 Собираю полный пакет документов и карту подачи...",
    }[mode]
    wait_msg = await message.reply(status_text)
    try:
        pdf_bytes, missing_notes = await generate_docs_pdf(tender_context, user_details, mode=mode)
        if missing_notes.strip():
            PENDING_DOCS[message.from_user.id] = {
                "context": tender_context,
                "mode": mode,
                "out_name": out_name,
                "user_details": user_details,
            }
            await wait_msg.edit_text(_format_document_questions({
                "questions": [missing_notes[:3500]],
                "warnings": warnings or [],
            }))
            return
        if not pdf_bytes.startswith(b"%PDF-"):
            raise RuntimeError("PDF generator returned invalid data")

        await wait_msg.delete()
        await message.answer_document(
            BufferedInputFile(pdf_bytes, filename=out_name),
            caption="✅ Готовый PDF-пакет на ФОП Мартова Лана Юріївна. Проверьте цены и данные перед подачей."
        )
        if warnings:
            await message.answer("⚠️ Предупреждения юриста:\n" + "\n".join(f"• {warning}" for warning in warnings))
    except Exception:
        logger.exception("PDF generation failed")
        await wait_msg.edit_text("❌ Не удалось подготовить PDF. Попробуйте ещё раз позже.")

async def _continue_pending_docs(message: types.Message, pending: dict):
    user_id = message.from_user.id
    user_details = (
        f"{pending['user_details']}\n\nВідповідь користувача:\n{message.text}".strip()
    )
    low = message.text.lower()
    bypass_questions = any(
        phrase in low for phrase in ("без вопросов", "без запитань", "формируй файл")
    )
    warnings = []
    try:
        if not bypass_questions:
            readiness = await check_document_readiness(
                pending["context"], user_details, mode=pending["mode"]
            )
            if not readiness["ready"]:
                pending["user_details"] = user_details
                PENDING_DOCS[user_id] = pending
                await message.answer(_format_document_questions(readiness))
                return
            warnings = readiness.get("warnings", [])

        PENDING_DOCS.pop(user_id, None)
        await _generate_and_send_docs(
            message,
            pending["context"],
            user_details,
            pending["mode"],
            pending["out_name"],
            warnings=warnings,
        )
    except Exception:
        logger.exception("Document readiness check failed")
        await message.answer("❌ Не удалось проверить ответы. Попробуйте ещё раз позже.")

@dp.message(F.text.regexp(r"(?is)^(/docs|/demand|/anc|/winner|формируй\s+файл|документы\s+победител\w*|документи\s+переможц\w*|(сделай|зроби|сгенерируй|згенеруй|сформируй|сформуй|подготовь|підготуй|нужны|потрібні|напиши|склади|обоснуй|обґрунтуй)\s+(справк|довідк|пакет|вимог|требован|анц|аномальн|документи переможц|документы победител))"))
async def handle_generate_docs(message: types.Message):
    if not await ensure_active(message):
        return
    saved = LAST_CONTEXT.get(message.from_user.id, "")
    if not saved:
        await message.reply("⚠️ Сначала скиньте ссылку на тендер или его файлы, чтобы я знал, под какого заказчика готовить документы.")
        return

    low = message.text.lower()
    pending = PENDING_DOCS.get(message.from_user.id)
    if any(w in low for w in ("вимог", "требован", "/demand")):
        mode = "demand"
    elif any(w in low for w in ("анц", "аномальн", "/anc")):
        mode = "anc"
    elif any(w in low for w in ("переможц", "победител", "/winner")):
        mode = "winner"
    else:
        mode = pending["mode"] if pending and "формируй" in low else "full"

    out_name = {
        "demand": "Vymoga_Prozorro_st24.pdf",
        "anc": "Obgruntuvannya_ANC.pdf",
        "winner": "Paket_Peremozhtsia_4dni.pdf",
        "full": "Paket_Dokumentiv_Martova_1178.pdf",
    }[mode]
    saved = LAST_CONTEXT[message.from_user.id]
    user_details = pending.get("user_details", "") if pending and pending["mode"] == mode else ""
    user_details = f"{user_details}\n\nЗапит користувача: {message.text}".strip()
    bypass_questions = any(
        phrase in low for phrase in ("без вопросов", "без запитань", "формируй файл")
    )

    try:
        if not bypass_questions and mode in ("full", "winner"):
            readiness = await check_document_readiness(saved, user_details, mode=mode)
            if not readiness["ready"]:
                PENDING_DOCS[message.from_user.id] = {
                    "context": saved,
                    "mode": mode,
                    "out_name": out_name,
                    "user_details": user_details,
                }
                await message.answer(_format_document_questions(readiness))
                return
        PENDING_DOCS.pop(message.from_user.id, None)
        await _generate_and_send_docs(
            message, saved, user_details, mode, out_name,
            warnings=readiness.get("warnings", []) if not bypass_questions else [],
        )
    except Exception:
        logger.exception("Document readiness check failed")
        await message.answer("❌ Не удалось проверить данные для документов. Попробуйте ещё раз позже.")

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
    wait_msg = await message.reply("⏳ Открываю тендер, вычитываю все приложения и ищу поставщиков...")
    ctx = await asyncio.to_thread(get_tender_full_info, url_match.group(1))
    if not ctx or ctx.startswith("ОШИБКА"):
        await wait_msg.edit_text(f"❌ {ctx}")
        return
    LAST_CONTEXT[message.from_user.id] = ctx
    PENDING_DOCS.pop(message.from_user.id, None)

    m_num = re.search(r"^Номер тендера:\s*(.+)$", ctx, re.M)
    m_title = re.search(r"^Назва:\s*(.+)$", ctx, re.M)
    t_num = m_num.group(1).strip() if m_num else ""
    t_title = m_title.group(1).strip() if m_title else ""

    analysis = await ask_ai(ctx)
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
    pending = PENDING_DOCS.get(message.from_user.id)
    if pending:
        await _continue_pending_docs(message, pending)
        return
    saved = LAST_CONTEXT.get(message.from_user.id, "")
    has_numbers = bool(re.search(r"\d", message.text))

    if saved and has_numbers and any(w in message.text.lower() for w in ("цена", "ціна", "закуп", "маржа", "грн", "посчитай", "порахуй", "выгодно", "вигідно")):
        wait_msg = await message.reply("💰 Считаю маржу и проверяю по условиям тендера...")
        prompt = (
            f"КОНТЕКСТ ТЕКУЩЕГО ТЕНДЕРА:\n{saved[:20000]}\n\nЗАПРОС ПОЛЬЗОВАТЕЛЯ:\n{message.text}\n\n"
            f"Посчитай себестоимость, бюджет, чистую маржу в грн и % (учитывая статус плательщика НДС 20%) и скажи, выгодно ли участвовать (около 15–20 строк, по сути)."
        )
    else:
        wait_msg = await message.reply("⚖️ Отвечаю как тендерный юрист Prozorro...")
        extra_ctx = f"\n(Справочно: если вопрос касается последнего открытого тендера, вот его данные:\n{saved[:12000]})" if saved else ""
        prompt = (
            f"ВОПРОС ПОЛЬЗОВАТЕЛЯ:\n{message.text}\n{extra_ctx}\n\n"
            f"Ответь как старший тендерный юрист Украины по платформе Prozorro и Постановлению КМУ № 1178: информативно, по существу, около 20 строк текста (без «газеты» и без обрывов) и на языке вопроса."
        )

    reply_text = await ask_ai(prompt, sys_override=PROZORRO_LEGAL_CODE)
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
    print("Бот-аналитик Prozorro запущен!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
