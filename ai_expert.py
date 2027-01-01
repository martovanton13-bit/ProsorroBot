import asyncio
import datetime
import io
import os
import re
import urllib.parse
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

SYSTEM_PROMPT = """
Ти — провідний тендерний експерт та юрист із публічних закупівель України (ЗУ «Про публічні закупівлі», Постанова КМУ № 1178).

СУВОРІ ПРАВИЛА ФОРМАТУ ТА ТОЧНОСТІ:
1. Використовуй ВИКЛЮЧНО реальні цифри, дати та вимоги з переданого тексту тендера і документації. КАТЕГОРИЧНО ЗАБОРОНЕНО вигадувати цифри, ціни чи номери телефонів!
2. ЗАБОРОНЕНО малювати широкі markdown-таблиці (|---|), пиши ТІЛЬКИ короткими маркованими списками, щоб відповідь гарантовано вмістила всі 5 блоків!
3. Мова відповіді — мова запиту користувача.

ОБОВ'ЯЗКОВА СТРУКТУРА ВІДПОВІДІ (УСІ 5 ПУНКТІВ ОБОВ'ЯЗКОВІ):

1. 💰 Ціна замовника:
   - Бюджет без ПДВ та з ПДВ (порахуй +20% або -20% точно).
   - Ринкова ціна (ТІЛЬКИ якщо є реальні цифри в блоці пошуку, інакше напиши «уточнити у постачальників»).

2. 📦 Товар та характеристики:
   - Короткий список позицій: назва, кількість, розміри/параметри, код ДК.

3. 📅 Строки та оплата:
   - Подача заявок до: [дата і час]
   - Поставка товару: [дата або строк]
   - Оплата: [через скільки днів прийдуть гроші, чи є аванс / післяплата]

4. 📄 Документи та підводні камені (Постанова № 1178):
   - Чіткий список документів/довідок/сертифікатів, які вимагає замовник, плюс приховані ризики та штрафи з договору.

5. 📞 Постачальники в Україні (3–4 шт.):
   - Візьми реальні українські компанії з блоку «ЖИВИЙ ПОШУК ПОСТАЧАЛЬНИКІВ» (або знайди через веб-пошук моделі). Формат: Назва компанії — реальний сайт (домен) — телефон (тільки якщо є в тексті пошуку, не вигадувати!).
"""

def normalize_ua_id(raw_id: str) -> str:
    trans = str.maketrans("асеорхАСЕОРХ", "aceopxACEOPX")
    return raw_id.strip().translate(trans)

def search_real_suppliers_web(product_query: str) -> str:
    cleaned = re.sub(r"\b\d+[\d\.,\-\*xх]*\b", " ", product_query)
    cleaned = re.sub(r"[^\w\sа-яА-ЯіІїЇєЄґҐ]", " ", cleaned)
    words = [w for w in cleaned.split() if len(w) >= 3][:4]
    short_q = " ".join(words).strip()
    if not short_q:
        return ""

    results = list()
    q_encoded = urllib.parse.quote(f"купити оптом {short_q} Україна виробник постачальник")

    try:
        r = requests.get(
            f"https://bing.com{q_encoded}&cc=UA&setlang=uk",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"},
            timeout=10
        )
        if r.status_code == 200:
            items = re.findall(r'<li class="b_algo"[^>]*>.*?<h2><a href="([^"]+)"[^>]*>(.*?)</a></h2>.*?(?:<p[^>]*>(.*?)</p>)?', r.text, re.S)
            for href, title, snip in items[:6]:
                if any(bad in href for bad in ("prozorro.gov.ua", "zakupivli.pro", "smarttender.biz", "clarity-project")):
                    continue
                t_clean = re.sub(r"<.*?>", "", title).strip()
                s_clean = re.sub(r"<.*?>", "", snip).strip()
                results.append(f"- {t_clean} | Сайт: {href} | Опис: {s_clean}")
    except Exception:
        pass

    return "\n".join(results[:5])
def extract_text_from_bytes(raw_bytes: bytes, filename: str) -> str:
    try:
        data = io.BytesIO(raw_bytes)
        fname = filename.lower()
        if fname.endswith(".pdf"):
            reader = pypdf.PdfReader(data)
            return "\n".join([page.extract_text() or "" for page in reader.pages[:30]])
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
                            out.append(f"\n=== {zname} ===\n{txt[:7500]}")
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
def doc_priority(doc: dict) -> int:
    t = (doc.get("title") or "").lower()
    if any(w in t for w in ("тендерн", "документац", "вимог", "техніч", "специфік", "додат", "догов")):
        return 0
    return 1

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
    end_date = data.get("tenderPeriod", {}).get("endDate", "Не вказано")
    enq_date = data.get("enquiryPeriod", {}).get("endDate", "Не вказано")

    items_list = data.get("items") or list()
    items_text = ""
    for idx, i in enumerate(items_list, 1):
        deliv_end = i.get("deliveryDate", {}).get("endDate", "")[:10]
        cpv = i.get("classification", {}).get("id", "")
        items_text += f"{idx}. {i.get('description', '')} (ДК {cpv}) — {i.get('quantity', '')} {i.get('unit', {}).get('name', '')} | Поставка до: {deliv_end or 'див. ТД'}\n"

    sorted_docs = sorted(data.get("documents") or list(), key=doc_priority)
    docs_text = ""
    for doc in sorted_docs[:10]:
        d_title = doc.get("title", "Документ")
        d_url = doc.get("url", "")
        if d_url:
            extracted = extract_text_from_url(d_url, d_title)
            if extracted.strip():
                docs_text += f"\n--- ДОКУМЕНТ: {d_title} ---\n{extracted[:6500]}\n"

    search_basis = items_list[0].get("description", title) if items_list else title
    live_suppliers = search_real_suppliers_web(search_basis)

    return (
        f"Номер тендера: {data.get('tenderID')}\n"
        f"Замовник: {data.get('procuringEntity', {}).get('name', 'Невідомо')}\n"
        f"Назва: {title}\n"
        f"Опис: {data.get('description', '')}\n"
        f"Бюджет замовника: {val.get('amount', 0)} {val.get('currency', 'UAH')} ({vat})\n"
        f"Кінцевий строк подання пропозицій: {end_date}\n"
        f"Період уточнень до: {enq_date}\n\n"
        f"ПОЗИЦІЇ ЗАКУПІВЛІ:\n{items_text}\n"
        f"ЖИВИЙ ПОШУК ПОСТАЧАЛЬНИКІВ В УКРАЇНІ:\n{live_suppliers or 'Не знайдено через швидкий пошук — використай веб-пошук моделі!'}\n\n"
        f"ПОВНИЙ ТЕКСТ ТЕНДЕРНОЇ ДОКУМЕНТАЦІЇ ТА ДОГОВОРУ:\n{docs_text[:20000]}"
    )

def ask_openrouter_fallback(system_text: str, user_text: str, max_out: int = 2200) -> str:
    if not OPENROUTER_API_KEY:
        return ""
    free_models = (
        "qwen/qwen-2.5-72b-instruct:free",
        "meta-llama/llama-3.3-70b-instruct:free",
        "mistralai/mistral-small-3.1-24b-instruct:free",
        "deepseek/deepseek-chat-v3-0324:free",
    )
    headers = {"Authorization": f"Bearer {OPENROUTER_API_KEY}", "Content-Type": "application/json"}
    for m in free_models:
        try:
            payload = {
                "model": m,
                "messages": [{"role": "system", "content": system_text}, {"role": "user", "content": user_text}],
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
                max_tokens=2200,
            )
            ans = chat_completion.choices[0].message.content
            if ans and ans.strip():
                return ans
        except Exception:
            continue

    or_ans = await asyncio.to_thread(ask_openrouter_fallback, SYSTEM_PROMPT, prompt, 2200)
    if or_ans and or_ans.strip():
        return or_ans

    return "⏳ Все бесплатные нейросети сейчас заняты. Повторите запрос через 30 секунд."

async def generate_docs_docx(tender_context: str, requisites: str) -> bytes:
    doc_prompt = (
        f"Ти — професійний тендерний юрист України. Склади офіційні довідки українською мовою для подання на Prozorro за Постановою КМУ № 1178.\n"
        f"ДАНІ ТЕНДЕРА:\n{tender_context[:14000]}\n\nРЕКВІЗИТИ УЧАСНИКА:\n{requisites}\n\n"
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
