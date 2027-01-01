import asyncio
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
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
groq_client = AsyncGroq(api_key=GROQ_API_KEY)

SCHEME = "https://"
API_HOST = "public-api.prozorro.gov.ua"

DEFAULT_KEYWORDS = (
    "генератор", "акумулятор", "акб", "зарядна станц",
    "дбж", "джерело безперебійн", "інвертор", "батаре",
    "сонячна панел", "стабілізатор", "електростанц"
)
CPV_PREFIXES = ("3112", "314", "3115")

STOP_WORDS = (
    "продукт", "харчуван", "м'ясо", "мясо", "молоко", "хліб", "овочі", "фрукти",
    "крупа", "цукор", "борошно", "олія", "сир", "масло", "риба", "яйця", "ковбас",
    "напої", "вода питна", "кейтеринг", "їдальн", "медикамент", "лікарськ", "препарат",
    "одяг", "взуття", "папір", "канцеляр", "прибиран", "ремонт доріг", "бензин", "дизпаливо"
)
STOP_CPV_PREFIXES = ("03", "15", "18", "33", "55", "85", "90")

STATUS_LABELS = {
    "active.tendering": "🟢 Подання пропозицій",
    "active.enquiries": "🟡 Період уточнень",
}

SYSTEM_PROMPT = """
Ти — тендерний експерт та юрист із публічних закупівель України (ЗУ «Про публічні закупівлі», Постанова КМУ № 1178).

СУВОРІ ПРАВИЛА ТОЧНОСТІ:
1. Видай ДУЖЕ КОРОТКУ, стислу вижимку (до 1300 символів загалом) мовою запиту користувача. Без води!
2. Використовуй ВИКЛЮЧНО факти з переданого тексту тендера та блоку «РЕЗУЛЬТАТИ ЖИВОГО ПОШУКУ В ІНТЕРНЕТІ».
3. КАТЕГОРИЧНО ЗАБОРОНЕНО вигадувати цифри, ціни, сайти чи номери телефонів! Якщо в тексті пошуку немає реального телефону компанії — напиши лише її назву та реальний сайт із пошуку.

СТРУКТУРА ВІДПОВІДІ:
1. 💰 Ціна замовника: Бюджет з ПДВ та без ПДВ (якщо вказано без ПДВ — порахуй +20% і навпаки). Орієнтовна ринкова ціна (за даними пошуку) та чи вигідно.
2. 📦 Характеристики: Точна назва, кількість, головні техвимоги (1–3 рядки).
3. 📄 Документи, умови та підводні камені (Постанова №1178): Які довідки/сертифікати потрібні, строк поставки, оплата (відстрочка/післяплата) та ризики.
4. 📞 Постачальники в Україні (3–4 шт.): Реальні компанії, знайдені в блоці живого пошуку (Назва — реальний сайт — телефон, якщо є в пошуку).
"""

def normalize_ua_id(raw_id: str) -> str:
    trans = str.maketrans("асеорхАСЕОРХ", "aceopxACEOPX")
    return raw_id.strip().translate(trans)

def stem_word(word: str) -> str:
    w = word.lower().strip(",.;:-")
    if len(w) > 5:
        return re.sub(r"(и|і|ів|їв|ами|ями|ах|ях|ом|ем|ою|ею|а|я|у|ю|е|є|о)$", "", w)
    return w

def search_real_suppliers_web(product_query: str) -> str:
    clean_q = re.sub(r"[^\w\s\-]", " ", product_query)[:80].strip()
    if not clean_q:
        return ""
    try:
        r = requests.post(
            "https://duckduckgo.com",
            data={"q": f"купити оптом {clean_q} Україна ціна контакти телефон"},
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            timeout=10
        )
        if r.status_code != 200:
            return ""
        snippets = re.findall(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</', r.text, re.S)
        lines = list()
        for href, title, snip in snippets[:6]:
            t_clean = re.sub(r"<.*?>", "", title).strip()
            s_clean = re.sub(r"<.*?>", "", snip).strip()
            lines.append(f"- {t_clean} | URL: {href} | Опис: {s_clean}")
        return "\n".join(lines)
    except Exception:
        return ""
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
    params = {"descending": 1, "limit": 100, "opt_fields": "tenderID,dateModified"}
    try:
        for _ in range(30):
            r = requests.get(base_url, params=params, timeout=10)
            if r.status_code != 200:
                break
            payload = r.json()
            for it in (payload.get("data") or list()):
                if it.get("tenderID") == ua_id:
                    return it["id"], ""
            nxt = payload.get("next_page", {}).get("offset")
            if not nxt:
                break
            params["offset"] = nxt
    except Exception:
        pass

    m_date = re.match(r"UA-(\d{4}-\d{2}-\d{2})-", ua_id, re.IGNORECASE)
    if m_date:
        try:
            target_dt = datetime.datetime.fromisoformat(m_date.group(1) + "T00:00:00+02:00")
            low_ts = target_dt.timestamp() - 86400
            high_ts = datetime.datetime.now(datetime.timezone.utc).timestamp()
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
    return "", f"Тендер {ua_id} закрыт в API (оборонная закупка №1275). Скиньте сюда .zip/.pdf/.docx файл — разберу!"

def get_tender_full_info(tender_id_or_url: str) -> str:
    raw = normalize_ua_id(tender_id_or_url)
    m = re.search(r"(UA-\d{4}-\d{2}-\d{2}-\d+-[a-z0-9]+|[a-f0-9]{32})", raw, re.IGNORECASE)
    if not m:
        return "ОШИБКА ПОИСКА: Не увидел номер тендера (UA-2026-...) в сообщении."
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
    title = data.get("title", "Без назви")
    items_text = "".join(
        f"{idx}. {i.get('description', '')} — {i.get('quantity', '')} {i.get('unit', {}).get('name', '')}\n"
        for idx, i in enumerate(data.get("items") or list(), 1)
    )
    docs_text = ""
    for doc in (data.get("documents") or list())[:8]:
        d_title = doc.get("title", "Документ")
        d_url = doc.get("url", "")
        if d_url:
            extracted = extract_text_from_url(d_url, d_title)
            if extracted.strip():
                docs_text += f"\n--- ДОКУМЕНТ: {d_title} ---\n{extracted[:6500]}\n"

    live_suppliers = search_real_suppliers_web(title)
    return (
        f"Номер: {data.get('tenderID')}\nЗамовник: {data.get('procuringEntity', {}).get('name', 'Невідомо')}\n"
        f"Назва: {title}\nОпис: {data.get('description', '')}\n"
        f"Бюджет: {val.get('amount', 0)} {val.get('currency', 'UAH')} ({vat})\n"
        f"Подання пропозицій до: {data.get('tenderPeriod', {}).get('endDate', 'Не вказано')}\n\n"
        f"ПОЗИЦІЇ ЗАКУПІВЛІ:\n{items_text}\n"
        f"РЕЗУЛЬТАТИ ЖИВОГО ПОШУКУ В ІНТЕРНЕТІ (ТІЛЬКИ РЕАЛЬНІ САЙТИ ТА ТЕЛЕФОНИ):\n{live_suppliers}\n\n"
        f"ТЕНДЕРНА ДОКУМЕНТАЦІЯ:\n{docs_text[:18000]}"
    )
def ask_openrouter_fallback(system_text: str, user_text: str, max_out: int = 1200) -> str:
    if not OPENROUTER_API_KEY:
        return ""
    free_models = (
        "qwen/qwen-2.5-72b-instruct:free",
        "meta-llama/llama-3.3-70b-instruct:free",
        "mistralai/mistral-small-3.1-24b-instruct:free",
        "deepseek/deepseek-chat-v3-0324:free",
    )
    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
    }
    for m in free_models:
        try:
            payload = {
                "model": m,
                "messages": [
                    {"role": "system", "content": system_text},
                    {"role": "user", "content": user_text},
                ],
                "temperature": 0.1,
                "max_tokens": max_out,
            }
            r = requests.post("https://openrouter.ai", json=payload, headers=headers, timeout=25)
            if r.status_code == 200:
                choices = r.json().get("choices") or list()
                if choices:
                    txt = choices[0].get("message", {}).get("content", "")
                    if txt.strip():
                        return txt
        except Exception:
            continue
    return ""

async def ask_ai(prompt: str) -> str:
    for model in ("groq/compound", "openai/gpt-oss-120b", "qwen/qwen3-32b", "llama-3.1-8b-instant"):
        try:
            chat_completion = await groq_client.chat.completions.create(
                messages=[{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}],
                model=model,
                temperature=0.1,
                max_tokens=1100,
            )
            ans = chat_completion.choices[0].message.content
            if ans and ans.strip():
                return ans
        except Exception:
            continue

    or_ans = await asyncio.to_thread(ask_openrouter_fallback, SYSTEM_PROMPT, prompt, 1100)
    if or_ans and or_ans.strip():
        return or_ans

    return "⏳ Все бесплатные модели сейчас заняты (минутный лимит). Повторите запрос через 30 секунд."

async def generate_docs_docx(tender_context: str, requisites: str) -> bytes:
    doc_prompt = (
        f"Ти — професійний тендерний юрист України. Склади офіційні довідки українською мовою для подання на Prozorro за Постановою КМУ № 1178.\n"
        f"ДАНІ ТЕНДЕРА:\n{tender_context[:12000]}\n\nРЕКВІЗИТИ УЧАСНИКА:\n{requisites}\n\n"
        f"Склади 3 окремі документи (розділяй їх рядком ===НОВИЙ_ДОКУМЕНТ===):\n"
        f"1. Довідка про відсутність підстав для відмови в участі (п. 47 Постанови КМУ № 1178).\n"
        f"2. Гарантійний лист щодо країни походження товару (відсутність товарів з РФ/РБ/Ірану) та вимог локалізації (за потреби).\n"
        f"3. Лист-згода з істотними умовами проєкту договору та технічними вимогами замовника.\n"
        f"Пиши офіційним діловим стилем, без зайвих коментарів, тільки готові тексти довідок із шапкою на Замовника та підписом Учасника."
    )
    raw_text = ""
    for model in ("openai/gpt-oss-120b", "qwen/qwen3-32b", "llama-3.1-8b-instant"):
        try:
            resp = await groq_client.chat.completions.create(
                messages=[{"role": "user", "content": doc_prompt}],
                model=model,
                temperature=0.1,
                max_tokens=3000,
            )
            raw_text = resp.choices[0].message.content or ""
            if raw_text.strip():
                break
        except Exception:
            continue
    if not raw_text.strip():
        raw_text = await asyncio.to_thread(ask_openrouter_fallback, "Ти тендерний юрист України.", doc_prompt, 3000)

    document = docx.Document()
    blocks = raw_text.split("===НОВИЙ_ДОКУМЕНТ===")
    for idx, block in enumerate(blocks):
        if idx > 0:
            document.add_page_break()
        for line in block.strip().splitlines():
            p = document.add_paragraph(line.replace("**", ""))
            p.paragraph_format.space_after = docx.shared.Pt(4)
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()

def parse_scan_params(raw_text: str, current_filter: dict) -> dict:
    text = re.sub(r"^/(scan|skan)(@\w+)?", "", raw_text, flags=re.IGNORECASE).strip()
    if not text:
        return dict(current_filter)
    nums = [int(n) for n in re.findall(r"\d+", text) if int(n) >= 100]
    min_p = current_filter["min_price"]
    max_p = current_filter["max_price"]
    if len(nums) >= 2:
        min_p, max_p = min(nums[0], nums[1]), max(nums[0], nums[1])
    elif len(nums) == 1:
        if re.search(r"(до|max|макс)", text, re.IGNORECASE):
            max_p = nums[0]
        else:
            min_p = nums[0]
            max_p = None
    cleaned = re.sub(r"\d+", " ", text.lower())
    cleaned = re.sub(r"\b(цена|ціна|от|від|до|грн|uah|бюджет|по|на|и|і)\b", " ", cleaned)
    raw_words = [w.strip(",.;:-") for w in cleaned.split() if len(w.strip(",.;:-")) >= 3]
    words = [stem_word(w) for w in raw_words]
    if words:
        return {"min_price": min_p, "max_price": max_p, "keywords": words, "raw_query": " ".join(raw_words), "use_cpv": False, "custom": True}
    return {"min_price": min_p, "max_price": max_p, "keywords": list(DEFAULT_KEYWORDS), "raw_query": "", "use_cpv": True, "custom": False}

def is_tender_relevant(t: dict, flt: dict) -> bool:
    if t.get("status") not in STATUS_LABELS:
        return False
    amount = t.get("value", {}).get("amount", 0)
    if flt["min_price"] is not None and amount < flt["min_price"]:
        return False
    if flt["max_price"] is not None and amount > flt["max_price"]:
        return False
    title = t.get("title", "").lower()
    items = t.get("items") or list()

    if not flt.get("custom"):
        if any(sw in title for sw in STOP_WORDS):
            return False
        for item in items:
            cpv = item.get("classification", {}).get("id", "")
            desc = item.get("description", "").lower()
            if cpv.startswith(STOP_CPV_PREFIXES) or any(sw in desc for sw in STOP_WORDS):
                return False

    if any(kw in title for kw in flt["keywords"]):
        return True
    for item in items:
        desc = item.get("description", "").lower()
        cpv = item.get("classification", {}).get("id", "")
        if any(kw in desc for kw in flt["keywords"]):
            return True
        if flt.get("use_cpv") and cpv.startswith(CPV_PREFIXES):
            return True
    return False

def format_tender_card(t: dict) -> str:
    ua_id = t.get("tenderID", "")
    title = t.get("title", "Без названия")
    amount = t.get("value", {}).get("amount", 0)
    status_text = STATUS_LABELS.get(t.get("status"), t.get("status", ""))
    end_date = t.get("tenderPeriod", {}).get("endDate", "")[:10]
    link = f"{SCHEME}prozorro.gov.ua/tender/{ua_id}"
    return (
        f"🔥 Подходящий тендер!\n\n📌 {title}\n📊 Статус: {status_text}\n"
        f"💰 Бюджет: {amount:,.0f} грн\n⏳ Подача до: {end_date or 'уточняется'}\n"
        f"🔢 Номер: {ua_id}\n🔗 Ссылка: {link}\n\nКиньте ссылку сюда для разбора."
    )
