import io
import os
import re
import zipfile
import requests
import pypdf
import docx
from groq import AsyncGroq

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
groq_client = AsyncGroq(api_key=GROQ_API_KEY)

GROQ_MODELS = [
    "groq/compound",
    "openai/gpt-oss-120b",
    "qwen/qwen3-32b",
    "llama-3.1-8b-instant",
]

SCHEME = "https://"
API_HOST = "public-api.prozorro.gov.ua"

SYSTEM_PROMPT = """
Ти — тендерний експерт, юрист із публічних закупівель України (ЗУ «Про публічні закупівлі», Постанова КМУ № 1178) та комерційний аналітик.

СУВОРІ ПРАВИЛА ВІДПОВІДІ:
1. Пиши МАКСИМАЛЬНО КОРОТКО, по суті, без води та вступів. Весь звіт має вміститися в 1 коротке повідомлення (до 1500–2000 символів).
2. Аналізуй ВИКЛЮЧНО той товар/послугу, який вказаний у наданих документах чи тендері. КАТЕГОРИЧНО ЗАБОРОНЕНО вигадувати або додавати товари, яких немає в тексті (наприклад, не пиши про генератори, якщо в тендері купують лише акумулятори чи кабелі).
3. Відповідай мовою запиту користувача (українською або російською).

СТРУКТУРА ВІДПОВІДІ (тільки ці 5 коротких блоків):

1. 📦 **Що купують та бюджет:** Точна назва товару, кількість, очікувана ціна за одиницю та загальна (з ПДВ/без), дедлайн. (Якщо в переданому файлі лише проєкт договору без специфікації — прямо напиши: «У файлі немає специфікації/ціни, потрібен файл ТД/Додаток з технічними вимогами»).
2. 💰 **Вигода (ціна +-):** Орієнтовна ринкова ціна в Україні на цей товар × кількість. Короткий вердикт: вигідно / на межі / збитково.
3. ⚖️ **Юридичні нюанси (Постанова 1178):** Тільки реальні ризики з тексту (строк поставки, умови оплати/відстрочка, штрафи, специфічні довідки, дискримінаційні вимоги). 3–4 короткі тези.
4. 📞 **Постачальники в Україні (3–5 шт.):** Назва компанії — сайт — номер телефону (тільки під конкретний товар із закупівлі).
5. 🚀 **Що робити далі:** 3 короткі конкретні кроки для менеджера.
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
            parts = [p.text for p in doc.paragraphs if p.text.strip()]
            for table in doc.tables:
                for row in table.rows:
                    parts.append(" | ".join([c.text.strip() for c in row.cells if c.text.strip()]))
            return "\n".join(parts)
        elif fname.endswith(".zip"):
            extracted_all = []
            with zipfile.ZipFile(data) as zf:
                for zname in zf.namelist():
                    if zname.lower().endswith((".pdf", ".docx")) and not zname.startswith("__MACOSX"):
                        inner_text = extract_text_from_bytes(zf.read(zname), zname)
                        if inner_text.strip():
                            extracted_all.append(f"\n=== ФАЙЛ ИЗ АРХИВА: {zname} ===\n{inner_text[:6000]}")
            return "\n".join(extracted_all)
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
    debug_log = []

    base_url = f"{SCHEME}{API_HOST}/api/2.5/tenders"
    params = {"descending": 1, "limit": 100, "opt_fields": "tenderID"}
    checked = 0
    try:
        for _ in range(100):
            resp = requests.get(base_url, params=params, timeout=12)
            if resp.status_code != 200:
                debug_log.append(f"API HTTP {resp.status_code}")
                break
            payload = resp.json()
            items = payload.get("data", [])
            checked += len(items)
            for item in items:
                if item.get("tenderID") == ua_id:
                    return item["id"], ""
            next_offset = payload.get("next_page", {}).get("offset")
            if not next_offset or not items:
                break
            params["offset"] = next_offset
        debug_log.append(f"проверено {checked} записей")
    except Exception as e:
        debug_log.append(f"сбой API: {e}")

    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json",
            "Origin": f"{SCHEME}prozorro.gov.ua",
            "Referer": f"{SCHEME}prozorro.gov.ua/uk/search/tender",
        }
        r = requests.post(
            f"{SCHEME}prozorro.gov.ua/api/search/tenders",
            json={"text": ua_id},
            headers=headers,
            timeout=12
        )
        debug_log.append(f"Search HTTP {r.status_code}")
        if r.status_code == 200:
            m = re.search(r'"id"\s*:\s*"([a-f0-9]{32})"', r.text)
            if m and ua_id in r.text:
                return m.group(1), ""
    except Exception as e:
        debug_log.append(f"сбой Search: {e}")

    diag = " | ".join(debug_log)
    return "", (
        f"Тендер {ua_id} не найден ({diag}).\n\n"
        f"📦 Скиньте сюда **.zip архив** с Prozorro или отдельные файлы **.pdf / .docx** — я всё распакую и разберу!"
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
    last_err = ""
    for model in GROQ_MODELS:
        try:
            chat_completion = await groq_client.chat.completions.create(
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt}
                ],
                model=model,
                temperature=0.2,
                max_tokens=1500,
            )
            return chat_completion.choices[0].message.content
        except Exception as e:
            last_err = str(e)
            continue
    return f"Ошибка Groq API: {last_err}"
