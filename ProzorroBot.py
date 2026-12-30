import asyncio
import io
import json
import os
import re
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from ai_expert import get_tender_full_info, ask_ai, extract_text_from_bytes, SCHEME

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
INVITE_CODE = os.getenv("INVITE_CODE", "vip2026")
ADMIN_ID = os.getenv("ADMIN_ID", "")
GROUP_ID = os.getenv("GROUP_ID", "")

bot = Bot(token=TELEGRAM_TOKEN)
dp = Dispatcher()

LAST_CONTEXT = dict()
USERS_FILE = "allowed_users.json"

def load_users() -> set:
    users = set()
    if os.path.exists(USERS_FILE):
        try:
            with open(USERS_FILE, "r", encoding="utf-8") as f:
                users.update(json.load(f))
        except Exception:
            pass
    for env_id in (ADMIN_ID, GROUP_ID):
        if env_id.strip().lstrip("-").isdigit():
            users.add(int(env_id.strip()))
    return users

def save_users(users: set):
    try:
        with open(USERS_FILE, "w", encoding="utf-8") as f:
            json.dump(list(users), f)
    except Exception:
        pass

ALLOWED_USERS = load_users()

@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    user_id = message.from_user.id
    parts = message.text.split(maxsplit=1)
    code = parts[1].strip() if len(parts) > 1 else ""
    if user_id in ALLOWED_USERS or code == INVITE_CODE:
        if user_id not in ALLOWED_USERS:
            ALLOWED_USERS.add(user_id)
            save_users(ALLOWED_USERS)
        bot_info = await bot.get_me()
        invite_link = f"{SCHEME}t.me/{bot_info.username}?start={INVITE_CODE}"
        await message.answer(
            "✅ Бот готов к работе!\n\n"
            "• Скиньте мне ссылку на тендер с Prozorro (или его номер UA-2026-...) — я прочитаю всю документацию и коротко распишу: суть, бюджет, что нужно по документам (Постанова №1178), риски и что делать дальше.\n"
            "• Если тендер закрытый — просто перешлите сюда .zip архив или .pdf/.docx файлы документации.\n"
            "• После разбора можете написать свою закупочную цену — я сразу посчитаю выгоду!\n\n"
            f"🔗 Пригласительная ссылка для команды:\n{invite_link}"
        )
    else:
        await message.answer("🔒 Это закрытый бот. Перейдите по пригласительной ссылке от владельца.")
@dp.message(F.document)
async def analyze_uploaded_doc(message: types.Message):
    if message.from_user.id not in ALLOWED_USERS:
        return
    doc = message.document
    fname = doc.file_name or ""
    if not fname.lower().endswith((".pdf", ".docx", ".zip")):
        await message.reply("⚠️ Отправьте документацию в формате .pdf, .docx или .zip архив с Prozorro.")
        return
    wait_msg = await message.reply(f"📄 Читаю {fname} и готовлю короткую выжимку...")
    buf = io.BytesIO()
    await bot.download(doc, destination=buf)
    text = await asyncio.to_thread(extract_text_from_bytes, buf.getvalue(), fname)
    if not text.strip():
        await wait_msg.edit_text("❌ Не удалось извлечь текст (возможно, документ отсканирован как картинка).")
        return
    ctx = f"Файл: {fname}\nКомментарий: {message.caption or ''}\n\n{text[:20000]}"
    LAST_CONTEXT[message.from_user.id] = ctx
    analysis = await ask_ai(ctx)
    await wait_msg.delete()
    clean = analysis.replace("**", "")
    for i in range(0, len(clean), 4000):
        await message.answer(clean[i:i+4000])

@dp.message(F.text.regexp(r"(?i)(prozorro\.gov\.ua|UA-\d{4}-\d{2}-\d{2}|[a-f0-9]{32})"))
async def analyze_tender_link(message: types.Message):
    if message.from_user.id not in ALLOWED_USERS:
        return
    if "/search/" in message.text:
        await message.reply("⚠️ Это ссылка на список поиска. Откройте конкретный тендер (/tender/UA-2026-...) и киньте ссылку сюда.")
        return
    match = re.search(r"(?i)(UA-\d{4}-\d{2}-\d{2}-\d+-[a-zа-яё0-9]+|[a-f0-9]{32})", message.text)
    if not match:
        await message.reply("Не увидел номер тендера. Киньте ссылку вида https://prozorro.gov.ua...")
        return
    wait_msg = await message.reply("⏳ Открываю тендер, читаю прикреплённую документацию и готовлю разбор...")
    ctx = await asyncio.to_thread(get_tender_full_info, match.group(1))
    if not ctx or ctx.startswith("ОШИБКА"):
        await wait_msg.edit_text(f"❌ {ctx}")
        return
    LAST_CONTEXT[message.from_user.id] = ctx
    analysis = await ask_ai(ctx)
    await wait_msg.delete()
    clean = analysis.replace("**", "")
    for i in range(0, len(clean), 4000):
        await message.answer(clean[i:i+4000])
@dp.message(F.text)
async def handle_followup_chat(message: types.Message):
    if message.from_user.id not in ALLOWED_USERS:
        return
    saved = LAST_CONTEXT.get(message.from_user.id, "")
    wait_msg = await message.reply("💬 Считаю и проверяю по документам...")
    if saved:
        prompt = (
            f"КОНТЕКСТ ТЕНДЕРА И ДОКУМЕНТАЦИИ:\n{saved[:16000]}\n\n"
            f"ВОПРОС ИЛИ ЦЕНА ОТ ПОЛЬЗОВАТЕЛЯ:\n{message.text}\n\n"
            f"Ответь максимально коротко и по делу. Если пользователь написал свои цены закупки — "
            f"посчитай себестоимость, сравни с бюджетом тендера, выведи маржу в грн и % и скажи, выгодно ли заходить."
        )
    else:
        prompt = f"Вопрос пользователя: {message.text}\nОтветь коротко как тендерный юрист по Prozorro (Украина). Напомни, что можно скинуть ссылку на тендер или файл ТД."
    reply_text = await ask_ai(prompt)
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
