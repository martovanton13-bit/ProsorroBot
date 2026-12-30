import asyncio
import io
import json
import os
import re
import requests
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from ai_expert import get_tender_full_info, ask_ai, extract_text_from_bytes, SCHEME, API_HOST

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
INVITE_CODE = os.getenv("INVITE_CODE", "vip2026")
MIN_BUDGET = int(os.getenv("MIN_BUDGET", "30000"))

KEYWORDS = [
    "генератор", "акумулятор", "акб", "зарядна станція",
    "дбж", "джерело безперебійного", "інвертор", "батарея"
]

bot = Bot(token=TELEGRAM_TOKEN)
dp = Dispatcher()

SEEN_TENDERS = set()
USERS_FILE = "allowed_users.json"

def load_users() -> set:
    if os.path.exists(USERS_FILE):
        try:
            with open(USERS_FILE, "r", encoding="utf-8") as f:
                return set(json.load(f))
        except Exception:
            return set()
    return set()

def save_users(users: set):
    try:
        with open(USERS_FILE, "w", encoding="utf-8") as f:
            json.dump(list(users), f)
    except Exception as e:
        print(f"Ошибка сохранения: {e}")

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
            "✅ Доступ открыт! Вы подписаны на рассылку свежих тендеров Prozorro.\n\n"
            "• Я автоматически присылаю сюда новые тендеры по генераторам и аккумуляторам.\n"
            "• Отправьте мне **ссылку на конкретный тендер** или его номер (`UA-2026-...`) — я прочитаю документацию по Постановлению №1178, посчитаю маржу и найду поставщиков.\n"
            "• Если закупка оборонная (закрытая) — просто **скиньте мне PDF или Word-файл** тендерной документации прямо в чат, и я разберу его!\n\n"
            f"🔗 Ссылка для сестры / команды:\n{invite_link}"
        )
    else:
        await message.answer("🔒 Это закрытый бот. Перейдите по пригласительной ссылке от владельца.")

@dp.message(F.document)
async def analyze_uploaded_doc(message: types.Message):
    if message.from_user.id not in ALLOWED_USERS:
        await message.answer("🔒 У вас нет доступа. Перейдите по пригласительной ссылке.")
        return

    doc = message.document
    fname = doc.file_name or ""
    if not fname.lower().endswith((".pdf", ".docx")):
        await message.reply("⚠️ Пока я умею читать только файлы формата **.pdf** и **.docx**. Скиньте документацию в одном из этих форматов.")
        return

    wait_msg = await message.reply(f"📄 Скачиваю и читаю файл **{fname}**, проверяю по Постановлению №1178 и ищу поставщиков...")
    buf = io.BytesIO()
    await bot.download(doc, destination=buf)
    text = await asyncio.to_thread(extract_text_from_bytes, buf.getvalue(), fname)

    if not text.strip():
        await wait_msg.edit_text("❌ Не удалось извлечь текст из файла (возможно, это скан в виде картинки).")
        return

    caption = message.caption or ""
    analysis = await ask_ai(
        f"Пользователь загрузил файл тендерной документации вручную (вероятно, закупка закрытая/оборонная).\n"
        f"Комментарий пользователя: {caption}\n"
        f"Имя файла: {fname}\n\n"
        f"ТЕКСТ ДОКУМЕНТА:\n{text[:18000]}"
    )

    await wait_msg.delete()
    for i in range(0, len(analysis), 4000):
        await message.answer(analysis[i:i+4000])

@dp.message(F.text.regexp(r"(?i)(prozorro\.gov\.ua|UA-\d{4}-\d{2}-\d{2}|[a-f0-9]{32})"))
async def analyze_tender_link(message: types.Message):
    if message.from_user.id not in ALLOWED_USERS:
        await message.answer("🔒 У вас нет доступа. Перейдите по пригласительной ссылке.")
        return

    if "/search/" in message.text:
        await message.reply(
            "⚠️ Вы отправили ссылку на **страницу поиска** (список тендеров).\n\n"
            "Нажмите на любой конкретный заказ из списка — чтобы в ссылке появилось `/tender/UA-2026-...` — и отправьте её мне."
        )
        return

    match = re.search(r"(?i)(UA-\d{4}-\d{2}-\d{2}-\d+-[a-zа-яё0-9]+|[a-f0-9]{32})", message.text)
    if not match:
        await message.reply("Не нашел ID тендера. Откройте конкретный заказ на Prozorro и отправьте ссылку вида `https://prozorro.gov.ua...`")
        return

    tender_id = match.group(1)
    wait_msg = await message.reply("⏳ Ищу тендер в базе Prozorro, читаю документацию и ищу поставщиков... Подождите 15–20 секунд.")

    context = await asyncio.to_thread(get_tender_full_info, tender_id)
    if not context or context.startswith("ОШИБКА"):
        await wait_msg.edit_text(f"❌ {context or 'Пустой ответ от API Prozorro'}")
        return

    analysis = await ask_ai(f"Проанализируй этот тендер максимально подробно:\n\n{context}")

    await wait_msg.delete()
    for i in range(0, len(analysis), 4000):
        await message.answer(analysis[i:i+4000])

async def monitor_prozorro():
    await asyncio.sleep(5)
    while True:
        try:
            url = f"{SCHEME}{API_HOST}/api/2.5/tenders"
            params = {"descending": 1, "limit": 50, "opt_fields": "tenderID,title,value,status"}
            resp = await asyncio.to_thread(requests.get, url, params=params, timeout=20)
            if resp.status_code == 200:
                tenders = resp.json().get("data", [])
                for t in tenders:
                    tid = t.get("id")
                    ua_id = t.get("tenderID")
                    if tid in SEEN_TENDERS:
                        continue
                    SEEN_TENDERS.add(tid)

                    if t.get("status") != "active.tendering":
                        continue

                    title = t.get("title", "").lower()
                    amount = t.get("value", {}).get("amount", 0)

                    if amount >= MIN_BUDGET and any(kw in title for kw in KEYWORDS):
                        link = f"{SCHEME}prozorro.gov.ua/tender/{ua_id}"
                        text = (
                            f"🔥 Новый подходящий тендер!\n\n"
                            f"📌 {t.get('title')}\n"
                            f"💰 Бюджет: {amount:,.0f} грн\n"
                            f"🔗 Ссылка: {link}\n\n"
                            f"Отправьте эту ссылку мне в ответ для полного разбора."
                        )
                        for uid in list(ALLOWED_USERS):
                            try:
                                await bot.send_message(uid, text)
                            except Exception as send_err:
                                print(f"Ошибка отправки {uid}: {send_err}")
        except Exception as e:
            print(f"Ошибка мониторинга: {e}")

        await asyncio.sleep(600)

async def handle_ping(request):
    return web.Response(text="ProzorroBot is alive!")

async def start_web_server():
    app = web.Application()
    app.router.add_get("/", handle_ping)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", "10000"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()

async def main():
    await start_web_server()
    asyncio.create_task(monitor_prozorro())
    print("Бот успешно запущен и мониторит Prozorro!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
