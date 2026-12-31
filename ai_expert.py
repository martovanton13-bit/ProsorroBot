import datetime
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

SCHEME = "https://"
API_HOST = "public-api.prozorro.gov.ua"

SYSTEM_PROMPT = """
Ти — тендерний експерт та юрист із публічних закупівель України (ЗУ «Про публічні закупівлі», Постанова КМУ № 1178).

ЗАВДАННЯ: Прочитай дані тендера та прикріплену тендерну документацію (ТД) і видай МАКСИМАЛЬНО КОРОТКУ, чітку шпаргалку без води (до 1800 символів), мовою запиту користувача.
Аналізуй ТІЛЬКИ те, що реально написано в тендері (нічого не вигадуй).

СТРУКТУРА ВІДПОВІДІ:

1. 📦 Суть та гроші: Що купують, кількість, бюджет (з ПДВ/без), дедлайн подання та строк поставки.
2. 💰 Ціна та вигода (+-): Орієнтовна ринкова ціна цього товару в Україні × кількість. Короткий вердикт: вигідно чи бюджет занижений.
3. 📄 Що по документах (Постанова №1178): Чіткий список, що саме вимагає замовник (довідки, сертифікати, аналогічні договори, забезпечення, локалізація).
4. ⚠️ Підводні камені: Умови оплати (відстрочка/післяплата), штрафи або дискримінаційні вимоги під «свого» постачальника.
5. 🚀 Що робити далі (1-2-3): 3 конкретні кроки прямо зараз.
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
    base_url = f"{SCHEME}{API_HOST}/api/2.5/tenders"

    # Сначала проверяем последние 3000 свежих обновлений (если тендер меняли недавно)
    params = {"descending": 1, "limit": 100, "opt_fields": "tenderID,dateModified"}
    oldest_ts = None
    try:
        for _ in range(30):
            r = requests.get(base_url, params=params, timeout=10)
            if r.status_code != 200:
                break
            payload = r.json()
            items = payload.get("data") or list()
            for it in items:
                if it.get("tenderID") == ua_id:
                    return it["id"], ""
            if items:
                oldest_ts = items[-1].get("dateModified")
            nxt = payload.get("next_page", {}).get("offset")
            if not nxt:
                break
            params["offset"] = nxt
    except Exception:
        pass

    # Бинарный поиск по timestamp в официальном API Prozorro (находит любой старый тендер за 2-3 сек)
    m_date = re.match(r"UA-(\d{4}-\d{2}-\d{2})-", ua_id, re.IGNORECASE)
    if m_date:
        try:
            target_dt = datetime.datetime.fromisoformat(m_date.group(1) + "T00:00:00+02:00")
            low_ts = target_dt.timestamp() - 86400
            high_ts = datetime.datetime.now(datetime.timezone.utc).timestamp()

            # Находим offset ближе к нужной дате
            for _ in range(12):
                mid_ts = (low_ts + high_ts) / 2
                r = requests.get(base_url, params={"offset": f"{mid_ts:.3f}", "limit": 10, "opt_fields": "tenderID,dateModified"}, timeout=10)
                if r.status_code != 200:
                    break
                items = r.json().get("data") or list()
                if not items:
                    high_ts = mid_ts
                    continue
                first_dt = datetime.datetime.fromisoformat(items[0]["dateModified"]).timestamp()
                if first_dt < target_dt.timestamp():
                    low_ts = mid_ts
                else:
                    high_ts = mid_ts

            # Сканируем вперед от найденной точки (до 5000 тендеров вокруг этой даты)
            scan_params = {"offset": f"{low_ts:.3f}", "limit": 100, "opt_fields": "tenderID"}
            for _ in range(50):
                r = requests.get(base_url, params=scan_params, timeout=10)
                if r.status_code != 200:
                    break
                payload = r.json()
                for it in (payload.get("data") or list()):
                    if it.get("tenderID") == ua_id:
                        return it["id"], ""
                nxt = payload.get("next_page", {}).get("offset")
                if not nxt:
                    break
                scan_params["offset"] = nxt
        except Exception:
            pass

    return "", (
        f"Тендер {ua_id} закрыт в публичном API (оборонная закупка по Постановлению №1275).\n"
        f"Скачайте со страницы тендера .zip архив или файлы (.pdf / .docx) и киньте прямо сюда — разберу за 5 секунд!"
    )

def get_tender_full_info(tender_id_or_url: str) -> str:
    raw = normalize_ua_id(tender_id_or_url)
    m = re.search(r"(UA-\d{4}-\d{2}-\d{2}-\d+-[a-z0-9]+|[a-f0-9]{32})", raw, re.IGNORECASE)
    if not m:
        return "ОШИБКА ПОИСКА: Не увидел номер тендера (UA-2026-...) в ссылке. Скопируйте номер тендера со страницы и отправьте его."

    internal_id = m.group(1)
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
    for model in ("groq/compound", "openai/gpt-oss-120b", "qwen/qwen3-32b", "llama-3.1-8b-instant"):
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
