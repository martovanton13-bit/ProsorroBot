import io
import os
import re
import requests
import pypdf
import docx
from groq import AsyncGroq

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
groq_client = AsyncGroq(api_key=GROQ_API_KEY)

PRIMARY_MODEL = "compound-beta"
FALLBACK_MODEL = "llama-3.3-70b-versatile"

SCHEME = "https://"
API_HOST = "public.api.openprocurement.org"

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

def normalize_ua_id(raw_id: str) -> str:
    """Переводит случайные кириллические буквы-двойники в латиницу."""
    trans = str.maketrans("асеорхАСЕОРХ", "aceopxACEOPX")
    return raw_id.strip().translate(trans)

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

def find_uuid_by_ua_id(ua_id: str) -> tuple[str, str]:
    """Ищет 32-значный внутренний ID через официальный API Prozorro и поисковый шлюз портала."""
    ua_id = normalize_ua_id(ua_id)

    # 1. Быстрый проход по свежим тендерам в официальном API (находит сегодняшние тендеры за 1–3 сек)
    base_url = f"{SCHEME}{API_HOST}/api/2.5/tenders"
    params = {"descending": 1, "limit": 100, "opt_fields": "tenderID"}
    try:
        for _ in range(25):
            resp = requests.get(base_url, params=params, timeout=10)
            if resp.status_code != 200:
                break
            payload = resp.json()
            items = payload.get("data", [])
            for item in items:
                if item.get("tenderID") == ua_id:
                    return item["id"], ""
            next_offset = payload.get("next_page", {}).get("offset")
            if not next_offset or not items:
                break
            params["offset"] = next_offset
    except Exception:
        pass

    # 2. Поиск старых тендеров через внутренний API веб-портала Prozorro
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/json, text/plain, */*",
        "Origin": f"{SCHEME}prozorro.gov.ua",
        "Referer": f"{SCHEME}prozorro.gov.ua/uk/search/tender?text={ua_id}",
    }
    try:
        search_url = f"{SCHEME}prozorro.gov.ua/api/search/tenders"
        s_resp = requests.post(search_url, data={"text": ua_id}, headers=headers, timeout=15)
        if s_resp.status_code == 200:
            hits = s_resp.json().get("data", [])
            for h in hits:
                if h.get("tenderID") == ua_id and h.get("id"):
                    return h["id"], ""
            match = re.search(r'"id"\s*:\s*"([a-f0-9]{32})"', s_resp.text)
            if match and ua_id in s_resp.text:
                return match.group(1), ""
    except Exception:
        pass

    # 3. Резервный поиск через публичный поиск площадки Zakupivli.Pro
    try:
        alt_url = f"{SCHEME}zakupivli.pro/api/v2/public/tenders"
        a_resp = requests.get(alt_url, params={"q": ua_id}, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        if a_resp.status_code == 200:
            match = re.search(r'([a-f0-9]{32})', a_resp.text)
            if match and ua_id in a_resp.text:
                return match.group(1), ""
    except Exception:
        pass

    return "", f"Не удалось найти тендер {ua_id}. Проверьте, не закрыт ли он (оборонные закупки скрыты в API) и точен ли номер."

def get_tender_full_info(tender_id_or_ua: str) -> str:
    internal_id = normalize_ua_id(tender_id_or_ua)
    if internal_id.upper().startswith("UA-"):
        internal_id, err = find_uuid_by_ua_id(internal_id)
        if not internal_id:
            return f"ОШИБКА ПОИСКА: {err}"

    resp = requests.get(f"{SCHEME}{API_HOST}/api/2.5/tenders/{internal_id}", timeout=15)
    if resp.status_code != 200:
        return f"ОШИБКА API: Не удалось открыть карточку {internal_id} (HTTP {resp.status_code})"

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
