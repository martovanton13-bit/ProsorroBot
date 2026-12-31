import asyncio
import io
import json
import os
import re
import requests
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.types import BufferedInputFile
from aiogram.filters import CommandStart, Command
from ai_expert import (
    get_tender_full_info, ask_ai, extract_text_from_bytes, generate_docs_docx,
    parse_scan_params, is_tender_relevant, format_tender_card,
    DEFAULT_KEYWORDS, STOP_WORDS, STATUS_LABELS, SCHEME, API_HOST
)

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
INVITE_CODE = os.getenv("INVITE_CODE", "vip2026")
DEFAULT_MIN_BUDGET = int(os.getenv("MIN_BUDGET", "30000"))
ADMIN_ID = os.getenv("ADMIN_ID", "")
GROUP_ID = os.getenv("GROUP_ID", "")

bot = Bot(token=TELEGRAM_TOKEN)
dp = Dispatcher()

SEEN_TENDERS = set()
LAST_CONTEXT = dict()
USERS_FILE = "allowed_users.json"
SEARCH_FILTER = {"min_price": DEFAULT_MIN_BUDGET, "max_price": None, "keywords": list(DEFAULT_KEYWORDS), "use_cpv": True}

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
            "✅ Бот готов! Авто-мониторинг Prozorro включён (энергетика, генераторы, АКБ, ДБЖ; еда исключена).\n\n"
            "• Поиск всех активных тендеров: /scan (или /scan цена 30000 до 60000)\n"
            "• Киньте ссылку на тендер или .zip/.pdf/.docx — дам короткую шпаргалку с ценой (с НДС/без), документами и поставщиками.\n"
            "• Напишите свою цену закупки — посчитаю маржу.\n"
            "• Напишите «сделай справки на ФОП/ТОВ ...» — пришлю готовый Word-файл (.docx) под этот тендер!\n\n"
            f"🔗 Ссылка для команды:\n{invite_link}"
        )
    else:
        await message.answer("🔒 Это закрытый бот. Перейдите по пригласительной ссылке от владельца.")

@dp.message(Command("scan", "skan"))
async def cmd_scan(message: types.Message):
    if message.from_user.id not in ALLOWED_USERS:
        return
    global SEARCH_FILTER
    SEARCH_FILTER = parse_scan_params(message.text or "", SEARCH_FILTER)
    p_info = f"от {SEARCH_FILTER['min_price']:,} грн" + (f" до {SEARCH_FILTER['max_price']:,} грн" if SEARCH_FILTER["max_price"] else "")
    kw_info = ", ".join(SEARCH_FILTER["keywords"][:4])
    wait_msg = await message.reply(f"🔎 Сканирую всю базу активных тендеров Prozorro (это займёт 10–15 сек)...\n💰 {p_info}\n🏷 {kw_info}")

    url = f"{SCHEME}{API_HOST}/api/2.5/tenders"
    params = {"descending": 1, "limit": 100, "opt_fields": "tenderID,title,value,status,tenderPeriod"}
    found = 0
    seen_now = set()

    for _ in range(150):
        resp = await asyncio.to_thread(requests.get, url, params=params, timeout=20)
        if resp.status_code != 200:
            break
        payload = resp.json()
        for t in (payload.get("data") or list()):
            tid = t.get("id")
            if tid in seen_now:
                continue
            seen_now.add(tid)

            if t.get("status") not in STATUS_LABELS:
                continue
            amount = t.get("value", {}).get("amount", 0)
            if SEARCH_FILTER["min_price"] is not None and amount < SEARCH_FILTER["min_price"]:
                continue
            if SEARCH_FILTER["max_price"] is not None and amount > SEARCH_FILTER["max_price"]:
                continue
            title_low = t.get("title", "").lower()
            if any(sw in title_low for sw in STOP_WORDS):
                continue

            matched = is_tender_relevant(t, SEARCH_FILTER)
            if not matched and any(w in title_low for w in ("електр", "обладнан", "живлен", "енерг", "запчаст", "акум", "генер", "станц", "батаре")):
                detail_r = await asyncio.to_thread(requests.get, f"{url}/{tid}", timeout=10)
                if detail_r.status_code == 200:
                    full_t = detail_r.json().get("data", {})
                    if is_tender_relevant(full_t, SEARCH_FILTER):
                        t = full_t
                        matched = True

            if matched:
                SEEN_TENDERS.add(tid)
                found += 1
                await message.answer(format_tender_card(t))
                if found >= 15:
                    break
        if found >= 15 or not payload.get("next_page", {}).get("offset"):
            break
        params["offset"] = payload["next_page"]["offset"]

    await wait_msg.edit_text(f"✅ Сканирование завершено! Найдено активных профильных тендеров: {found} (проверено {len(seen_now)} записей).\nФильтр ({p_info}) сохранён.")
@dp.message(F.document)
async def analyze_uploaded_doc(message: types.Message):
    if message.from_user.id not in ALLOWED_USERS:
        return
    doc = message.document
    fname = doc.file_name or ""
    if not fname.lower().endswith((".pdf", ".docx", ".zip")):
        await message.reply("⚠️ Отправьте .pdf, .docx или .zip архив с Prozorro.")
        return
    wait_msg = await message.reply(f"📄 Читаю {fname}...")
    buf = io.BytesIO()
    await bot.download(doc, destination=buf)
    text = await asyncio.to_thread(extract_text_from_bytes, buf.getvalue(), fname)
    if not text.strip():
        await wait_msg.edit_text("❌ Не удалось извлечь текст (возможно, скан).")
        return
    ctx = f"Файл: {fname}\nКомментарий: {message.caption or ''}\n\n{text[:20000]}"
    LAST_CONTEXT[message.from_user.id] = ctx
    analysis = await ask_ai(ctx)
    await wait_msg.delete()
    clean = analysis.replace("**", "")
    for i in range(0, len(clean), 4000):
        await message.answer(clean[i:i+4000])

@dp.message(F.text.regexp(r"(?i)(https?://|UA-\d{4}-\d{2}-\d{2}|[a-f0-9]{32})"))
async def analyze_tender_link(message: types.Message):
    if message.from_user.id not in ALLOWED_USERS:
        return
    if "/search/" in message.text:
        await message.reply("⚠️ Это ссылка на поиск. Откройте конкретный тендер и киньте ссылку сюда.")
        return
    url_match = re.search(r"(https?://\S+|UA-\d{4}-\d{2}-\d{2}-\d+-[a-zа-яё0-9]+|[a-f0-9]{32})", message.text, re.IGNORECASE)
    if not url_match:
        return
    wait_msg = await message.reply("⏳ Открываю тендер, читаю документацию и ищу реальных поставщиков...")
    ctx = await asyncio.to_thread(get_tender_full_info, url_match.group(1))
    if not ctx or ctx.startswith("ОШИБКА"):
        await wait_msg.edit_text(f"❌ {ctx}")
        return
    LAST_CONTEXT[message.from_user.id] = ctx
    analysis = await ask_ai(ctx)
    await wait_msg.delete()
    clean = analysis.replace("**", "")
    for i in range(0, len(clean), 4000):
        await message.answer(clean[i:i+4000])

@dp.message(F.text.regexp(r"(?i)(справк|довідк|пакет документ|сгенерируй|згенеруй|/docs)"))
async def handle_generate_docs(message: types.Message):
    if message.from_user.id not in ALLOWED_USERS:
        return
    saved = LAST_CONTEXT.get(message.from_user.id, "")
    if not saved:
        await message.reply("⚠️ Сначала скиньте ссылку на тендер или его файлы, чтобы я знал, под какого заказчика делать справки.")
        return
    wait_msg = await message.reply("📝 Формирую пакет справок по Постановлению №1178 в Word (.docx)...")
    try:
        docx_bytes = await generate_docs_docx(saved, message.text)
        file_obj = BufferedInputFile(docx_bytes, filename="Dovidky_Prozorro_1178.docx")
        await wait_msg.delete()
        await message.answer_document(file_obj, caption="✅ Готовые справки по Постановлению №1178. Проверьте реквизиты, распечатайте и подпишите КЭП.")
    except Exception as e:
        await wait_msg.edit_text(f"❌ Ошибка генерации документа: {e}")

@dp.message(F.text.startswith("/"))
async def ignore_unknown_commands(message: types.Message):
    if message.from_user.id not in ALLOWED_USERS:
        return
    await message.reply("ℹ️ Доступные команды:\n• /scan цена 30000 до 60000 — поиск тендеров по фильтрам\n• Или просто скиньте ссылку на тендер / архив ТД.")

@dp.message(F.text)
async def handle_followup_chat(message: types.Message):
    if message.from_user.id not in ALLOWED_USERS:
        return
    saved = LAST_CONTEXT.get(message.from_user.id, "")
    wait_msg = await message.reply("💬 Считаю и проверяю по тендеру...")
    if saved:
        prompt = (
            f"КОНТЕКСТ ТЕНДЕРА:\n{saved[:16000]}\n\nСООБЩЕНИЕ ПОЛЬЗОВАТЕЛЯ:\n{message.text}\n\n"
            f"Ответь максимально коротко. Если указана закупочная цена — посчитай себестоимость, бюджет, чистую маржу в грн и % и скажи, выгодно ли."
        )
    else:
        prompt = f"Вопрос: {message.text}\nОтветь коротко как тендерный специалист по Prozorro (Украина). Напомни, что можно скинуть ссылку или файл ТД."
    reply_text = await ask_ai(prompt)
    await wait_msg.delete()
    clean = reply_text.replace("**", "")
    for i in range(0, len(clean), 4000):
        await message.answer(clean[i:i+4000])

async def monitor_prozorro():
    await asyncio.sleep(5)
    url = f"{SCHEME}{API_HOST}/api/2.5/tenders"
    offset = None
    try:
        r = await asyncio.to_thread(requests.get, url, params={"descending": 1, "limit": 1}, timeout=15)
        if r.status_code == 200:
            offset = r.json().get("prev_page", {}).get("offset")
    except Exception:
        pass
    while True:
        try:
            params = {"offset": offset, "limit": 100, "opt_fields": "tenderID,title,value,status,items,tenderPeriod"} if offset else {"descending": 1, "limit": 100, "opt_fields": "tenderID,title,value,status,items,tenderPeriod"}
            while True:
                resp = await asyncio.to_thread(requests.get, url, params=params, timeout=20)
                if resp.status_code != 200:
                    break
                payload = resp.json()
                t_list = payload.get("data") or list()
                for t in t_list:
                    tid = t.get("id")
                    if tid not in SEEN_TENDERS:
                        SEEN_TENDERS.add(tid)
                        if is_tender_relevant(t, SEARCH_FILTER):
                            for uid in list(ALLOWED_USERS):
                                try:
                                    await bot.send_message(uid, format_tender_card(t))
                                except Exception:
                                    pass
                nxt = payload.get("next_page", {}).get("offset")
                if offset and nxt:
                    offset = nxt
                    params["offset"] = offset
                if len(t_list) < 100:
                    if not offset and nxt:
                        offset = nxt
                    break
        except Exception as e:
            print(f"Ошибка мониторинга: {e}")
        await asyncio.sleep(300)

async def start_web_server():
    app = web.Application()
    app.router.add_get("/", lambda r: web.Response(text="OK"))
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "10000"))).start()

async def main():
    await start_web_server()
    asyncio.create_task(monitor_prozorro())
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
