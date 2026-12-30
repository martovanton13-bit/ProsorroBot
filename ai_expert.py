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
READER_PREFIX = "https://jina.ai"

def find_uuid_by_ua_id(ua_id: str) -> tuple[str, str]:
    ua_id = normalize_ua_id(ua_id)

    for target in (
        f"{READER_PREFIX}{SCHEME}prozorro.gov.ua/uk/tender/{ua_id}",
        f"{READER_PREFIX}{SCHEME}prozorro.gov.ua/tender/{ua_id}",
    ):
        try:
            r = requests.get(target, headers={"User-Agent": "Mozilla/5.0"}, timeout=18)
            if r.status_code == 200:
                m = re.search(r'([a-f0-9]{32})', r.text)
                if m:
                    return m.group(1), ""
        except Exception:
            pass

    base_url = f"{SCHEME}{API_HOST}/api/2.5/tenders"
    params = {"descending": 1, "limit": 100, "opt_fields": "tenderID"}
    try:
        for _ in range(60):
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
        f"Не удалось автоматически открыть {ua_id} (вероятно, закупка скрыта по Постановлению №1275 или ещё не проиндексирована).\n"
        f"Скачайте со страницы тендера .zip архив или файлы (.pdf / .docx) и киньте прямо сюда в чат — я прочитаю за 5 секунд!"
    )
def get_tender_full_info(tender_id_or_url: str) -> str:
    raw = normalize_ua_id(tender_id_or_url)
    internal_id = ""
    fallback_web_text = ""

    m = re.search(r"(UA-\d{4}-\d{2}-\d{2}-\d+-[a-z0-9]+|[a-f0-9]{32})", raw, re.IGNORECASE)
    if m:
        internal_id = m.group(1)

    if raw.startswith("http"):
        try:
            clean_url = raw.split("#")[0]
            jr = requests.get(f"{READER_PREFIX}{clean_url}", headers={"User-Agent": "Mozilla/5.0"}, timeout=18)
            if jr.status_code == 200 and len(jr.text) > 300:
                fallback_web_text = jr.text[:16000]
                if not internal_id:
                    m_ua = re.search(r"(UA-\d{4}-\d{2}-\d{2}-\d+-[a-z0-9]+)", jr.text, re.IGNORECASE)
                    if m_ua:
                        internal_id = normalize_ua_id(m_ua.group(1))
                m_hex = re.search(r'([a-f0-9]{32})', jr.text)
                if m_hex:
                    internal_id = m_hex.group(1)
        except Exception:
            pass

    if internal_id and internal_id.upper().startswith("UA-"):
        found_hex, err = find_uuid_by_ua_id(internal_id)
        if found_hex:
            internal_id = found_hex
        elif fallback_web_text:
            return f"ДАННЫЕ СО СТРАНИЦЫ ТЕНДЕРА:\n{fallback_web_text}"
        else:
            return f"ОШИБКА ПОИСКА: {err}"

    if not internal_id:
        if fallback_web_text:
            return f"ДАННЫЕ СО СТРАНИЦЫ ТЕНДЕРА:\n{fallback_web_text}"
        return "ОШИБКА ПОИСКА: Не удалось распознать номер тендера. Киньте ссылку вида https://prozorro.gov.ua... или файлы ТД."

    resp = requests.get(f"{SCHEME}{API_HOST}/api/2.5/tenders/{internal_id}", timeout=15)
    if resp.status_code != 200:
        if fallback_web_text:
            return f"ДАННЫЕ СО СТРАНИЦЫ ТЕНДЕРА:\n{fallback_web_text}"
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
