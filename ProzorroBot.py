import asyncio
import io
import json
import os
import re
import requests
import pypdf
import docx
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from groq import AsyncGroq

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
INVITE_CODE = os.getenv("INVITE_CODE", "vip2026")

MIN_BUDGET = int(os.getenv("MIN_BUDGET", "30000"))
KEYWORDS = [
    "генератор", "акумулятор", "акб", "зарядна станція",
    "дбж", "джерело безперебійного", "інвертор", "батарея"
]

bot = Bot(token=TELEGRAM_TOKEN)
dp = Dispatcher()
groq_client = AsyncGroq(api_key=GROQ_API_KEY)

PRIMARY_MODEL = "compound-beta"
FALLBACK_MODEL = "llama-3.3-70b-versatile"

SEEN_TENDERS = set()
USERS_FILE = "allowed_users.json"
SCHEME = "https://"
PROZORRO_WEB = "prozorro.gov.ua"
API_HOST = "public.api.openprocurement.org"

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
        print(f"Ошибка сохранения пользователей: {e}")

ALLOWED_USERS = load_users()

SYSTEM_PROMPT = """
Ти — провідний тендерний експерт, юрист із публічних закупівель України та комерційний аналітик.
Ти досконало знаєш Закон України «Про публічні закупівлі» та Постанову КМУ № 1178 (особливості закупівель під час воєнного стану: вимоги до локалізації товарів, підстави для відхилення, оскарження дискримінаційних вимог, забезпечення тендерної пропозиції, 24 години на виправлення помилок).

Твоя спеціалізація: генератори (дизельні, бензинові, інверторні), акумулятори (AGM, GEL, LiFePO4, стартерні), зарядні станції, ДБЖ, інвертори.

Коли тобі передають дані тендера та витяг із тендерної документації (ТД), дай чітку, структуровану відповідь мовою запиту користувача:

1. **Суть та бюджет:** Що саме купують, кількість, очікувана вартість (з ПДВ чи без), кінцевий строк подання пропозицій.
2. **Оцінка вигоди та ринкова ціна:** Пошукай актуальні ринкові/гуртові ціни в Україні на ці моделі. Напиши прямо: вигідно заходити чи бюджет занижений, яка орієнтовна маржа.
3. **Юридичний аудит документації (ЗСУ / Постанова 1178):**
   - Які специфічні довідки вимагаються (аналогічні договори, сертифікати, авторизаційні листи від виробника, підтвердження локалізації для генераторів тощо).
   - Чи є дискримінаційні вимоги під «свого» постачальника (наприклад, прив'язка до конкретного бренду без слів «або еквівалент», нереальні строки поставки 1–2 дні).
   - Умови оплати (післяплата, відстрочка платежу) та штрафні санкції.
4. **Можливі постачальники в Україні:** Знайди 3–5 реальних українських постачальників, імпортерів або виробників цього обладнання. Вкажи назву компанії, її сайт та актуальний номер телефону відділу продажу.
5. **Покроковий план дій:** Конкретні кроки (1, 2, 3), що робити менеджеру прямо зараз для перемоги.
"""

def extract_text_from_url(url: str) -> str:
    try:
        resp = requests.get(url, timeout=20)
        if resp.status_code != 200:
            return ""
        content_type = resp.headers.get("Content-Type", "").lower()
        data = io.BytesIO(resp.content)

        if "pdf" in content_type or url.lower().endswith(".pdf"):
            reader = pypdf.PdfReader(data)
            text = [page.extract_text() or "" for page in reader.pages[:15]]
            return "\n".join(text)

        elif "word" in content_type or "officedocument" in content_type or url.lower().endswith(".docx"):
            doc = docx.Document(data)
            return "\n".join([p.text for p in doc.paragraphs])
    except Exception as e:
        return f"[Ошибка чтения файла: {e}]"
    return ""

def get_tender_full_info(tender_id_or_ua: str) -> str:
    internal_id = tender_id_or_ua

    if tender_id_or_ua.startswith("UA-"):
        search_url = f"{SCHEME}{PROZORRO_WEB}/api/search/tenders"
        res = requests.get(search_url, params={"text": tender_id_or_ua}, timeout=15)
        if res.status_code == 200:
            items = res.json().get("data", [])
            if items:
                internal_id = items[0]["id"]
            else:
                return ""
        else:
            return ""

    resp = requests.get(f"{SCHEME}{API_HOST}/api/2.5/tenders/{internal_id}", timeout=15)
    if resp.status_code != 200:
        return ""

    data = resp.json().get("data", {})
    title = data.get("title", "Без названия")
    desc = data.get("description", "")
    value = data.get("value", {})
    amount = value.get("amount", 0)
    currency = value.get("currency", "UAH")
    vat = "с НДС" if value.get("valueAddedTaxIncluded") else "без НДС"
    procuring_entity = data.get("procuringEntity", {}).get("name", "Неизвестный заказчик")
    tender_period = data.get("tenderPeriod", {}).get("endDate", "Не указано")
    method = data.get("procurementMethodType", "")

    items_text = ""
    for idx, item in enumerate(data.get("items", []), 1):
        i_desc = item.get("description", "")
        i_qty = item.get("quantity", "")
        i_unit = item.get("unit", {}).get("name", "")
        items_text += f"{idx}. {i_desc} — {i_qty} {i_unit}\n"

    docs_text = ""
    for doc in data.get("documents", [])[:6]:
        doc_title = doc.get("title", "Документ")
        doc_url = doc.get("url", "")
        if doc_url and any(ext in doc_title.lower() for ext in [".pdf", ".docx"]):
            extracted = extract_text_from_url(doc_url)
            if extracted.strip():
                docs_text += f"\n--- ФАЙЛ: {doc_title} ---\n{extracted[:6000]}\n"

    return (
        f"ID тендера: {data.get('tenderID')}\n"
        f"Заказчик: {procuring_entity}\n"
        f"Тип процедуры: {method}\n"
        f"Название: {title}\n"
        f"Описание: {desc}\n"
        f"Бюджет: {amount} {currency} ({vat})\n"
        f"Срок подачи предложений до: {tender_period}\n\n"
        f"ПОЗИЦИИ ЗАКУПКИ:\n{items_text}\n"
        f"ВЫДЕРЖКИ ИЗ ДОКУМЕНТАЦИИ:\n{docs_text[:18000]}"
    )

async def ask_ai(prompt: str) -> str:
    for model in (PRIMARY_MODEL, FALLBACK_MODEL):
        try:
            chat_completion = await groq_client.chat.completions.create(
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt}
                ],
                model=model,
                temperature=0.3,
                max_tokens=3500,
            )
            return chat_completion.choices[0].message.content
        except Exception as e:
            if model == FALLBACK_MODEL:
                return f"Ошибка Groq API: {e}"
    return "Не удалось получить ответ от нейросети."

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
            "Что я умею:\n"
            "1. Автоматически присылаю сюда новые тендеры по генераторам и аккумуляторам.\n"
            "2. Разбираю любой тендер по ссылке — просто отправьте мне ссылку на тендер с prozorro.gov.ua, "
            "и я изучу всю документацию по Постановлению №1178, посчитаю маржу, найду поставщиков с телефонами и дам план действий.\n\n"
            f"🔗 Ссылка-приглашение для вашей команды (например, для сестры):\n{invite_link}"
        )
    else:
        await message.answer("🔒 Это закрытый бот. Перейдите по специальной пригласительной ссылке от владельца.")

@dp.message(F.text.contains("prozorro.gov.ua"))
async def analyze_tender_link(message: types.Message):
    if message.from_user.id not in ALLOWED_USERS:
        await message.answer("🔒 У вас нет доступа. Перейдите по пригласительной ссылке от владельца.")
        return

    match = re.search(r"(UA-\d{4}-\d{2}-\d{2}-\d+-[a-z0-9]+|[a-f0-9]{32})", message.text)
    if not match:
        await message.reply("Не нашел ID тендера в ссылке. Убедитесь, что ссылка ведет на страницу тендера.")
        return

    tender_id = match.group(1)
    wait_msg = await message.reply("⏳ Скачиваю тендер, читаю документацию и ищу поставщиков в сети... Подождите 15–20 секунд.")

    context = await asyncio.to_thread(get_tender_full_info, tender_id)
    if not context:
        await wait_msg.edit_text("❌ Не удалось загрузить данные тендера из Prozorro API.")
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

