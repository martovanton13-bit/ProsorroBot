import asyncio
import io
import os
import re
import requests
import pypdf
import docx
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from groq import AsyncGroq

# ================= НАСТРОЙКИ ИЗ ПЕРЕМЕННЫХ ОКРУЖЕНИЯ =================
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROUP_CHAT_ID = os.getenv("GROUP_CHAT_ID", "")  # например: -1001234567890

MIN_BUDGET = int(os.getenv("MIN_BUDGET", "30000"))
KEYWORDS = [
    "генератор", "акумулятор", "акб", "зарядна станція",
    "дбж", "джерело безперебійного", "інвертор", "батарея"
]
# =====================================================================

bot = Bot(token=TELEGRAM_TOKEN)
dp = Dispatcher()
groq_client = AsyncGroq(api_key=GROQ_API_KEY)

PRIMARY_MODEL = "compound-beta"
FALLBACK_MODEL = "llama-3.3-70b-versatile"

SEEN_TENDERS = set()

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
        res = requests.get(f"https://prozorro.gov.ua{tender_id_or_ua}", timeout=15)
        if res.status_code == 200:
            items = res.json().get("data", [])
            if items:
                internal_id = items[0]["id"]
            else:
                return ""
        else:
            return ""

    tender_api = f"https://openprocurement.org{internal_id}"
    resp = requests.get(tender_api, timeout=15)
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
    await message.answer(
        "Привет! Я тендерный аналитик Prozorro.\n\n"
        "• Автоматически мониторю свежие тендеры по генераторам и аккумуляторам и отправляю их в группу.\n"
        "• Скинь мне ссылку на любой тендер (например, https://prozorro.gov.ua...), "
        "и я изучу документацию по Постановлению №1178, посчитаю маржу, найду поставщиков в Украине с телефонами и дам план действий."
    )

@dp.message(F.text.contains("prozorro.gov.ua"))
async def analyze_tender_link(message: types.Message):
    match = re.search(r"(UA-\d{4}-\d{2}-\d{2}-\d+-[a-z0-9]+|[a-f0-9]{32})", message.text)
    if not match:
        await message.reply("Не нашел ID тендера в ссылке. Убедись, что ссылка ведет на страницу тендера.")
        return

    tender_id = match.group(1)
    wait_msg = await message.reply("⏳ Скачиваю тендер, читаю документацию и ищу поставщиков в сети... Подожди 15–20 секунд.")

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
            url = "https://openprocurement.org"
            resp = await asyncio.to_thread(requests.get, url, timeout=20)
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
                        link = f"https://prozorro.gov.ua{ua_id}"
                        text = (
                            f"🔥 Новый подходящий тендер!\n\n"
                            f"📌 {t.get('title')}\n"
                            f"💰 Бюджет: {amount:,.0f} грн\n"
                            f"🔗 Ссылка: {link}\n\n"
                            f"Отправьте эту ссылку боту для полного разбора документов и поиска поставщиков."
                        )
                        if GROUP_CHAT_ID:
                            try:
                                await bot.send_message(GROUP_CHAT_ID, text)
                            except Exception as send_err:
                                print(f"Ошибка отправки в группу: {send_err}")
        except Exception as e:
            print(f"Ошибка мониторинга: {e}")

        await asyncio.sleep(600)

async def main():
    asyncio.create_task(monitor_prozorro())
    print("Бот успешно запущен и мониторит Prozorro!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
