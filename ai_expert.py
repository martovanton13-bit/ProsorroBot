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
    trans = str.maketrans("асеорхАСЕОРХ", "aceopxACEOPX")
    return raw_id.strip().translate(trans)

def extract_text_from_bytes(raw_bytes: bytes, filename: str) -> str:
    try:
        data = io.BytesIO(raw_bytes)
        fname = filename.lower()
        if fname.endswith(".pdf"):
            reader = pypdf.PdfReader(data)
            return "\n".join([page.extract_text() or "" for page in reader.pages[:20]])
        elif fname.endswith(".docx"):
            doc = docx.Document(data)
            return "\n".join([p.text for p in doc.paragraphs])
    except Exception as e:
        return f"[Ошибка чтения файла {filename}: {e}]"
    return ""

def extract_text_from_url(url: str, title: str = "") -> str:
    try:
        resp = requests.get(url, timeout=20)
        if resp.status_code != 200:
            return ""
        content_type = resp.headers.get("Content-Type", "").lower()
        if "pdf" in content_type or url.lower().endswith(".pdf") or title.lower().endswith(".pdf"):
            return extract_text_from_bytes(resp.content, "doc.pdf")
        elif "word" in content_type or "officedocument" in content_type or url.lower().endswith(".docx") or title.lower().endswith(".docx"):
            return extract_text_from_bytes(resp.content, "doc.docx")
    except Exception as e:
        return f"[Ошибка скачивания файла: {e}]"
    return ""

def find_uuid_by_ua_id(ua_id: str) -> tuple[str, str]:
    ua_id = normalize_ua_id(ua_id)

    # Способ 1: Поиск по всем лентам официального API (включая mode=_all_ для спец. и оборонных закупок)
    base_url = f"{SCHEME}{API_HOST}/api/2.5/tenders"
    for mode in [None, "_all_"]:
        params = {"descending": 1, "limit": 100, "opt_fields": "tenderID"}
        if mode:
            params["mode"] = mode
        try:
            for _ in range(30):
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

    # Способ 2: Поисковый шлюз портала Prozorro (GET и POST варианты)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Referer": f"{SCHEME}prozorro.gov.ua/uk/search/tender?text={ua_id}",
    }
    search_endpoints = [
        ("GET", f"{SCHEME}prozorro.gov.ua/api/search/tenders", {"text": ua_id}),
        ("POST", f"{SCHEME}prozorro.gov.ua/api/search/tenders", {"text": ua_id}),
        ("GET", f"{SCHEME}prozorro.gov.ua/api/2.5/tenders", {"tenderID": ua_id}),
    ]
    for method, s_url, payload_data in search_endpoints:
        try:
            if method == "GET":
                s_resp = requests.get(s_url, params=payload_data, headers=headers, timeout=12)
            else:
                s_resp = requests.post(s_url, json=payload_data, headers=headers, timeout=12)
            if s_resp.status_code == 200:
                match = re.search(r'"id"\s*:\s*"([a-f0-9]{32})"', s_resp.text)
                if match and ua_id in s_resp.text:
                    return match.group(1), ""
        except Exception:
            pass

    # Способ 3: Поиск через открытый API площадок (SmartTender / Zakupivli.Pro / E-Tender)
    mirrors = [
        (f"{SCHEME}zakupivli.pro/api/v2/public/tenders", {"q": ua_id}),
        (f"{SCHEME}smarttender.biz/api/tenders/search", {"query": ua_id}),
    ]
    for m_url, m_params in mirrors:
        try:
            m_resp = requests.get(m_url, params=m_params, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
            if m_resp.status_code == 200 and ua_id in m_resp.text:
                match = re.search(r'([a-f0-9]{32})', m_resp.text)
                if match:
                    return match.group(1), ""
        except Exception:
            pass

    return "", (
        f"Тендер {ua_id} закрыт для публичного API (оборонная закупка по Постановлению № 1275).\n\n"
        f"💡 **Как разобрать его прямо сейчас:** скачайте файлы тендерной документации (PDF или DOCX) со своей площадки и просто **отправьте их сюда в чат** — я всё прочитаю и сделаю полный разбор!"
    )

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
            extracted = extract_text_from_url(doc_url, doc_title)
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
