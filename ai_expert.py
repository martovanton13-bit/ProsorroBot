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
Ти — досвідчений тендерний фахівець та юрист із публічних закупівель України (ЗУ «Про публічні закупівлі», Постанова КМУ № 1178).

ЗАВДАННЯ: Користувач скинув тендер або документацію. Прочитай усе та видай МАКСИМАЛЬНО КОРОТКУ, зрозумілу шпаргалку без води (до 1800 символів), мовою запиту користувача.
Аналізуй ТІЛЬКИ те, що реально написано в тендері (нічого не вигадуй).

СТРУКТУРА ВІДПОВІДІ:

1. 📦 **Суть та гроші:** Що купують, кількість, бюджет (з ПДВ/без), кінцевий строк подання та строк поставки.
2. 💰 **Ціна та вигода (+-):** Орієнтовна ринкова ціна цього товару в Україні × кількість. Коротко: чи нормальний бюджет і чи є сенс заходити.
3. 📄 **Що по документах (Постанова №1178):** Чіткий список, що саме вимагає замовник від учасника (які довідки, сертифікати, аналогічні договори, забезпечення пропозиції/договору, локалізація тощо).
4. ⚠️ **Підводні камені:** Умови оплати (відстрочка/післяплата), жорсткі штрафи або дискримінаційні вимоги під «свого» постачальника (якщо є).
5. 🚀 **Що робити далі (1-2-3):** Конкретний покроковий план дій прямо зараз.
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
            return "\n".join([page.extract_text() or "" for page in reader.pages[:25]])
        elif fname.endswith(".docx"):
            doc = docx.Document(data)
            parts = [p.text for p in doc.paragraphs if p.text.strip()]
            for table in doc.tables:
                for row in table.rows:
                    parts.append(" | ".join([c.text.strip() for c in row.cells if c.text.strip()]))
            return "\n".join(parts)
        elif fname.endswith(".zip"):
            out = list()
            with zipfile.ZipFile(data) as zf:
                for zname in zf.namelist():
                    if zname.lower().endswith((".pdf", ".docx")) and not zname.startswith("__MACOSX"):
                        txt = extract_text_from_bytes(zf.read(zname), zname)
                        if txt.strip():
                            out.append(f"\n=== {zname} ===\n{txt[:7000]}")
            return "\n".join(out)
    except Exception as e:
        return f"[Помилка читання {filename}: {e}]"
    return ""

def extract_text_from_url(url: str, title: str = "") -> str:
    try:
        resp = requests.get(url, timeout=20)
        if resp.status_code != 200:
            return ""
        ct = resp.headers.get("Content-Type", "").lower()
        t_low = (title or url).lower()
        if "pdf" in ct or t_low.endswith(".pdf"):
            return extract_text_from_bytes(resp.content, "file.pdf")
        if "word" in ct or "officedocument" in ct or t_low.endswith(".docx"):
            return extract_text_from_bytes(resp.content, "file.docx")
        if "zip" in ct or t_low.endswith(".zip"):
            return extract_text_from_bytes(resp.content, "file.zip")
    except Exception:
        pass
    return ""
def find_uuid_by_ua_id(ua_id: str) -> tuple[str, str]:
    ua_id = normalize_ua_id(ua_id)

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Origin": f"{SCHEME}prozorro.gov.ua",
        "Referer": f"{SCHEME}prozorro.gov.ua/uk/search/tender",
    }
    for url, payload in (
        (f"{SCHEME}prozorro.gov.ua/api/search/tenders", {"text": ua_id}),
        (f"{SCHEME}prozorro.gov.ua/api/search/tenders", {"query": ua_id}),
    ):
        try:
            r = requests.post(url, json=payload, headers=headers, timeout=12)
            if r.status_code == 200 and ua_id in r.text:
                m = re.search(r'"id"\s*:\s*"([a-f0-9]{32})"', r.text)
                if m:
                    return m.group(1), ""
        except Exception:
            pass

    mirrors = (
        (f"{SCHEME}zakupivli.pro/api/v2/public/tenders", {"q": ua_id}),
        (f"{SCHEME}clarity-project.info/api/tender.search", {"q": ua_id}),
    )
    for m_url, m_params in mirrors:
        try:
            mr = requests.get(m_url, params=m_params, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
            if mr.status_code == 200 and ua_id in mr.text:
                m = re.search(r'([a-f0-9]{32})', mr.text)
                if m:
                    return m.group(1), ""
        except Exception:
            pass

    base_url = f"{SCHEME}{API_HOST}/api/2.5/tenders"
    params = {"descending": 1, "limit": 100, "opt_fields": "tenderID"}
    try:
        for _ in range(50):
            resp = requests.get(base_url, params=params, timeout=10)
            if resp.status_code != 200:
                break
            data = resp.json()
            for item in (data.get("data") or list()):
                if item.get("tenderID") == ua_id:
                    return item["id"], ""
            nxt = data.get("next_page", {}).get("offset")
            if not nxt:
                break
            params["offset"] = nxt
    except Exception:
        pass

    return "", (
        f"Не удалось автоматически забрать {ua_id} из API (возможно, закупка закрытая по Постановлению №1275).\n"
        f"Скачайте со страницы тендера архив или файлы (.pdf / .docx) и киньте прямо сюда в чат — я всё прочитаю!"
    )
def get_tender_full_info(tender_id_or_url: str) -> str:
    raw = normalize_ua_id(tender_id_or_url)
    internal_id = ""

    m = re.search(r"(UA-\d{4}-\d{2}-\d{2}-\d+-[a-z0-9]+|[a-f0-9]{32})", raw, re.IGNORECASE)
    if m:
        internal_id = m.group(1)
    elif raw.startswith("http"):
        try:
            page = requests.get(raw, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            if page.status_code == 200:
                m_page = re.search(r"(UA-\d{4}-\d{2}-\d{2}-\d+-[a-z0-9]+)", page.text, re.IGNORECASE)
                if m_page:
                    internal_id = normalize_ua_id(m_page.group(1))
                else:
                    m_hex = re.search(r'"(?:tender_?id|id)"\s*:\s*"([a-f0-9]{32})"', page.text, re.IGNORECASE)
                    if m_hex:
                        internal_id = m_hex.group(1)
        except Exception as e:
            return f"ОШИБКА: Не удалось открыть ссылку площадки ({e})"

    if not internal_id:
        return "ОШИБКА ПОИСКА: Не удалось найти номер тендера (UA-...) по этой ссылке. Скопируйте номер UA-2026-... или скиньте файлы ТД."

    if internal_id.upper().startswith("UA-"):
        internal_id, err = find_uuid_by_ua_id(internal_id)
        if not internal_id:
            return f"ОШИБКА ПОИСКА: {err}"

    resp = requests.get(f"{SCHEME}{API_HOST}/api/2.5/tenders/{internal_id}", timeout=15)
    if resp.status_code != 200:
        return f"ОШИБКА API: Не удалось открыть карточку {internal_id} (HTTP {resp.status_code})"

    data = resp.json().get("data", {})
    val = data.get("value", {})
    vat = "з ПДВ" if val.get("valueAddedTaxIncluded") else "без ПДВ"

    items_text = ""
    for idx, i in enumerate(data.get("items") or list(), 1):
        items_text += f"{idx}. {i.get('description', '')} — {i.get('quantity', '')} {i.get('unit', {}).get('name', '')}\n"

    docs_text = ""
    for doc in (data.get("documents") or list())[:8]:
        d_title = doc.get("title", "Документ")
        d_url = doc.get("url", "")
        if d_url:
            extracted = extract_text_from_url(d_url, d_title)
            if extracted.strip():
                docs_text += f"\n--- ДОКУМЕНТ: {d_title} ---\n{extracted[:6500]}\n"

    return (
        f"Номер: {data.get('tenderID')}\n"
        f"Замовник: {data.get('procuringEntity', {}).get('name', 'Невідомо')}\n"
        f"Назва: {data.get('title', 'Без назви')}\n"
        f"Опис: {data.get('description', '')}\n"
        f"Бюджет: {val.get('amount', 0)} {val.get('currency', 'UAH')} ({vat})\n"
        f"Подання пропозицій до: {data.get('tenderPeriod', {}).get('endDate', 'Не вказано')}\n\n"
        f"ПОЗИЦІЇ ЗАКУПІВЛІ:\n{items_text}\n"
        f"ТЕНДЕРНА ДОКУМЕНТАЦІЯ:\n{docs_text[:20000]}"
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
                max_tokens=1600,
            )
            return chat_completion.choices[0].message.content
        except Exception as e:
            last_err = str(e)
            continue
    return f"Ошибка нейросети: {last_err}"
