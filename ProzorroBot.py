import asyncio
import io
import json
import os
import re
import requests
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart, Command
from ai_expert import get_tender_full_info, ask_ai, extract_text_from_bytes, SCHEME, API_HOST

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
INVITE_CODE = os.getenv("INVITE_CODE", "vip2026")
MIN_BUDGET = int(os.getenv("MIN_BUDGET", "30000"))

ADMIN_ID = os.getenv("ADMIN_ID", "")
GROUP_ID = os.getenv("GROUP_ID", "")

KEYWORDS = (
    "генератор", "акумулятор", "акб", "зарядна станція",
    "дбж", "джерело безперебійного", "інвертор", "батарея"
)
CPV_PREFIXES = ("3112", "314", "3115")

bot = Bot(token=TELEGRAM_TOKEN)
dp = Dispatcher()

SEEN_TENDERS = set()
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
    except Exception as e:
        print(f"Ошибка сохранения: {e}")

ALLOWED_USERS = load_users()

def is_tender_relevant(t: dict) -> bool:
    if t.get("status") not in ("active.tendering", "active.enquiries"):
        return False
    amount = t.get("value", {}).get("amount", 0)
    if amount < MIN_BUDGET:
        return False

    title = t.get("title", "").lower()
    if any(kw in title for kw in KEYWORDS):
        return True

    items = t.get("items") or list()
    for item in items:
        desc = item.get("description", "").lower()
        cpv = item.get("classification", {}).get("id", "")
        if any(kw in desc for kw in KEYWORDS) or cpv.startswith(CPV_PREFIXES):
            return True

    return False

def format_tender_card(t: dict) -> str:
    ua_id = t.get("tenderID", "")
    title = t.get("title", "Без названия")
    amount = t.get("value", {}).get("amount", 0)
    end_date = t.get("tenderPeriod", {}).get("endDate", "")[:10]
    link = f"{SCHEME}prozorro.gov.ua/tender/{ua_id}"
    return (
        f"🔥 Новый подходящий тендер!\n\n"
        f"📌 {title}\n"
        f"💰 Бюджет: {amount:,.0f} грн\n"
        f"⏳ Подача до: {end_date or 'уточняется'}\n"
        f"🔢 Номер: {ua_id}\n"
        f"🔗 Ссылка: {link}\n\n"
        f"Киньте ссылку или архив ТД сюда для разбора."
    )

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
            "✅ Доступ открыт! Авто-мониторинг Prozorro активен.\n\n"
            "• Бот сам проверяет Prozorro каждые 5 минут и присылает тендеры по генераторам, АКБ, ИБП и инверторам.\n"
            "• Нажмите /scan, чтобы прямо сейчас просканировать последние 300 тендеров.\n"
            "• Киньте ссылку, номер (UA-2026-...) или .zip/.pdf/.docx файл — сделаю разбор.\n"
            "• После разбора можете просто написать мне свои закупочные цены или задать любой вопрос по тендеру — я пересчитаю маржу и отвечу!\n\n"
            f"🔗 Ссылка для команды:\n{invite_link}"
        )
    else:
        await message.answer("🔒 Это закрытый бот. Перейдите по пригласительной ссылке от владельца.")

@dp.message(Command("scan"))
async def cmd_scan(message: types.Message):
    if message.from_user.id not in ALLOWED_USERS:
        await message.answer("🔒 Нет доступа. Введите пригласительную ссылку.")
        return

    wait_msg = await message.reply("🔎 Сканирую последние 300 тендеров в Prozorro...")
    url = f"{SCHEME}{API_HOST}/api/2.5/tenders"
    params = {"descending": 1, "limit": 100, "opt_fields": "tenderID,title,value,status,items,tenderPeriod"}
    found = 0

    for _ in range(3):
        resp = await asyncio.to_thread(requests.get, url, params=params, timeout=20)
        if resp.status_code != 200:
            break
        payload = resp.json()
        tenders_list = payload.get("data") or list()
        for t in tenders_list:
            tid = t.get("id")
            if tid in SEEN_TENDERS:
                continue
            if is_tender_relevant(t):
                SEEN_TENDERS.add(tid)
                found += 1
                await message.answer(format_tender_card(t))
        next_offset = payload.get("next_page", {}).get("offset")
        if not next_offset:
            break
        params["offset"] = next_offset

    await wait_msg.edit_text(f"✅ Сканирование завершено. Найдено новых тендеров: {found}.")@dp.message(F.document)
async def analyze_uploaded_doc(message: types.Message):
    if message.from_user.id not in ALLOWED_USERS:
        await message.answer("🔒 У вас нет доступа. Перейдите по пригласительной ссылке.")
        return

    doc = message.document
    fname = doc.file_name or ""
    if not fname.lower().endswith((".pdf", ".docx", ".zip")):
        await message.reply("⚠️ Поддерживаются форматы .pdf, .docx и .zip архивы с Prozorro.")
        return

    wait_msg = await message.reply(f"📄 Читаю {fname}, проверяю по Постановлению №1178 и ищу поставщиков...")
    buf = io.BytesIO()
    await bot.download(doc, destination=buf)
    text = await asyncio.to_thread(extract_text_from_bytes, buf.getvalue(), fname)

    if not text.strip():
        await wait_msg.edit_text("❌ Не удалось извлечь текст из файла (возможно, это скан в виде картинки).")
        return

    caption = message.caption or ""
    full_context = f"Имя файла: {fname}\nКомментарий: {caption}\n\nТЕКСТ ДОКУМЕНТОВ:\n{text[:18000]}"
    LAST_CONTEXT[message.from_user.id] = full_context

    analysis = await ask_ai(full_context)

    await wait_msg.delete()
    clean_text = analysis.replace("**", "")
    for i in range(0, len(clean_text), 4000):
        await message.answer(clean_text[i:i+4000])

@dp.message(F.text.regexp(r"(?i)(prozorro\.gov\.ua|UA-\d{4}-\d{2}-\d{2}|[a-f0-9]{32})"))
async def analyze_tender_link(message: types.Message):
    if message.from_user.id not in ALLOWED_USERS:
        await message.answer("🔒 У вас нет доступа. Перейдите по пригласительной ссылке.")
        return

    if "/search/" in message.text:
        await message.reply("⚠️ Это ссылка на общий поиск. Откройте конкретный тендер (/tender/UA-2026-...) и киньте ссылку или его архив.")
        return

    match = re.search(r"(?i)(UA-\d{4}-\d{2}-\d{2}-\d+-[a-zа-яё0-9]+|[a-f0-9]{32})", message.text)
    if not match:
        await message.reply("Не нашел ID тендера. Отправьте ссылку вида https://prozorro.gov.ua...")
        return

    tender_id = match.group(1)
    wait_msg = await message.reply("⏳ Загружаю тендер и делаю краткий разбор...")

    context = await asyncio.to_thread(get_tender_full_info, tender_id)
    if not context or context.startswith("ОШИБКА"):
        await wait_msg.edit_text(f"❌ {context or 'Пустой ответ от API Prozorro'}")
        return

    LAST_CONTEXT[message.from_user.id] = context
    analysis = await ask_ai(context)

    await wait_msg.delete()
    clean_text = analysis.replace("**", "")
    for i in range(0, len(clean_text), 4000):
        await message.answer(clean_text[i:i+4000])

@dp.message(F.text)
async def handle_followup_chat(message: types.Message):
    if message.from_user.id not in ALLOWED_USERS:
        await message.answer("🔒 У вас нет доступа. Перейдите по пригласительной ссылке.")
        return

    saved_context = LAST_CONTEXT.get(message.from_user.id, "")
    wait_msg = await message.reply("💬 Считаю и проверяю по тендеру...")

    if saved_context:
        prompt = (
            f"КОНТЕКСТ ПОСЛЕДНЕГО ТЕНДЕРА / ДОКУМЕНТАЦИИ:\n{saved_context[:14000]}\n\n"
            f"СООБЩЕНИЕ ПОЛЬЗОВАТЕЛЯ (цены или вопрос):\n{message.text}\n\n"
            f"Ответь максимально коротко и по делу. Если пользователь указал свои закупочные цены — "
            f"точно посчитай общую себестоимость, бюджет тендера, чистую маржу в грн и %, и напиши: выгодно заходить или нет."
        )
    else:
        prompt = (
            f"СООБЩЕНИЕ ПОЛЬЗОВАТЕЛЯ:\n{message.text}\n\n"
            f"Ответь коротко как тендерный специалист по Prozorro (Украина). Если не хватает данных тендера — напомни, что можно скинуть ссылку или файл ТД."
        )

    reply_text = await ask_ai(prompt)
    await wait_msg.delete()
    clean_text = reply_text.replace("**", "")
    for i in range(0, len(clean_text), 4000):
        await message.answer(clean_text[i:i+4000])

async def monitor_prozorro():
    await asyncio.sleep(5)
    url = f"{SCHEME}{API_HOST}/api/2.5/tenders"
    forward_offset = None

    try:
        init_resp = await asyncio.to_thread(requests.get, url, params={"descending": 1, "limit": 1}, timeout=15)
        if init_resp.status_code == 200:
            forward_offset = init_resp.json().get("prev_page", {}).get("offset")
    except Exception as e:
        print(f"Ошибка инициализации мониторинга: {e}")

    while True:
        try:
            if not forward_offset:
                params = {"descending": 1, "limit": 100, "opt_fields": "tenderID,title,value,status,items,tenderPeriod"}
            else:
                params = {"offset": forward_offset, "limit": 100, "opt_fields": "tenderID,title,value,status,items,tenderPeriod"}

            while True:
                resp = await asyncio.to_thread(requests.get, url, params=params, timeout=20)
                if resp.status_code != 200:
                    break
                payload = resp.json()
                tenders_list = payload.get("data") or list()

                for t in tenders_list:
                    tid = t.get("id")
                    if tid in SEEN_TENDERS:
                        continue
                    SEEN_TENDERS.add(tid)

                    if is_tender_relevant(t):
                        card = format_tender_card(t)
                        for uid in list(ALLOWED_USERS):
                            try:
                                await bot.send_message(uid, card)
                            except Exception as send_err:
                                print(f"Ошибка отправки {uid}: {send_err}")

                next_offset = payload.get("next_page", {}).get("offset")
                if forward_offset and next_offset:
                    forward_offset = next_offset
                    params["offset"] = forward_offset

                if len(tenders_list) < 100:
                    if not forward_offset and next_offset:
                        forward_offset = next_offset
                    break
        except Exception as e:
            print(f"Ошибка мониторинга: {e}")

        await asyncio.sleep(300)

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

