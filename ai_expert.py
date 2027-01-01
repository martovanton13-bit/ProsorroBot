import asyncio
from concurrent.futures import ThreadPoolExecutor
import datetime
import io
import os
import re
import zipfile
import requests
import pypdf
import docx
from groq import AsyncGroq

# ==========================================
# КАРТОЧКА ВАШЕЙ КОМПАНИИ (заполните в кавычках)
# ==========================================
COMPANY_PROFILE = """
Назва учасника: ФОП [Впишіть ПІБ або назву ТОВ]
Код ЄДРПОУ / РНОКПП: [Впишіть код]
Юридична та поштова адреса: [Впишіть адресу]
Банківські реквізити (IBAN, банк, МФО): [Впишіть реквізити]
Телефон / Email: [Впишіть контакти]
Посада та ПІБ підписанта: Фізична особа-підприємець [Впишіть ПІБ]
Статус платника податків: [Платник єдиного податку 3 групи без ПДВ / Платник ПДВ]
"""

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
   - Точний перелік усіх документів, довідок, додатків та сертифікатів, які вимагає замовник, плюс приховані ризики та штрафи з договору.

5. 📞 Постачальники в Україні (3–4 шт.):
   - Візьми реальні українські компанії з блоку «ЖИВИЙ ПОШУК ПОСТАЧАЛЬНИКІВ». Формат: Назва компанії — реальний сайт (домен) — телефон (тільки якщо є в тексті пошуку, не вигадувати!).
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
    search_url = f"{SCHEME}https://bing.com"
    params = {"q": f"купити оптом {short_q} Україна виробник постачальник", "cc": "UA", "setlang": "uk"}
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"}

    try:
        r = requests.get(search_url, params=params, headers=headers, timeout=5)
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

    return "\n".join(results[:4])
def extract_text_from_bytes(raw_bytes: bytes, filename: str) -> str:
    try:
        data = io.BytesIO(raw_bytes)
        fname = filename.lower()
        if fname.endswith(".pdf"):
            reader = pypdf.PdfReader(data)
            return "\n".join([page.extract_text() or "" for page in reader.pages[:40]])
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
                            out.append(f"\n=== ФАЙЛ: {zname} ===\n{txt[:12000]}")
            return "\n".join(out)
    except Exception as e:
        return f"[Помилка читання {filename}: {e}]"
    return ""

def extract_text_from_url(url: str, title: str = "") -> str:
    try:
        resp = requests.get(url, timeout=8)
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
    browser_headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

    params = {"descending": 1, "limit": 100, "opt_fields": "tenderID"}
    try:
        for _ in range(15):
            r = requests.get(base_url, params=params, timeout=6)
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

    try:
        br = requests.get(f"{SCHEME}https://bing.com", params={"q": f'"{ua_id}"'}, headers=browser_headers, timeout=5)
        if br.status_code == 200:
            m_hex = re.search(r'([a-f0-9]{32})', br.text)
            if m_hex:
                return m_hex.group(1), ""
    except Exception:
        pass

    m_date = re.match(r"UA-(\d{4}-\d{2}-\d{2})-", ua_id, re.IGNORECASE)
    if m_date:
        day_str = m_date.group(1)
        scan_params = {"offset": f"{day_str}T00:00:00Z", "limit": 100, "opt_fields": "tenderID"}
        try:
            for _ in range(250):
                r = requests.get(base_url, params=scan_params, timeout=6)
                if r.status_code != 200:
                    break
                payload = r.json()
                items = payload.get("data") or list()
                for it in items:
                    if it.get("tenderID") == ua_id:
                        return it["id"], ""
                nxt = payload.get("next_page", {}).get("offset")
                if not nxt or len(items) < 100:
                    break
                scan_params["offset"] = nxt
        except Exception:
            pass

    return "", (
        f"Не удалось открыть {ua_id} по номеру (возможно, закупка закрытая или новая).\n"
        f"💡 Скопируйте 32-значный код под названием тендера на странице Prozorro — открою мгновенно!"
    )
def doc_priority(doc: dict) -> int:
    t = (doc.get("title") or "").lower()
    if any(w in t for w in ("тендерн", "документац", "вимог", "техніч", "специфік", "додат", "догов")):
        return 0
    return 1

def _fetch_single_doc(doc: dict) -> str:
    d_title = doc.get("title", "Документ")
    d_url = doc.get("url", "")
    if not d_url:
        return ""
    extracted = extract_text_from_url(d_url, d_title)
    if extracted.strip():
        return f"\n--- ДОКУМЕНТ: {d_title} ---\n{extracted[:12000]}\n"
    return ""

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
    resp = requests.get(f"{SCHEME}{API_HOST}/api/2.5/tenders/{internal_id}", timeout=10)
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

    sorted_docs = sorted(data.get("documents") or list(), key=doc_priority)[:8]
    search_basis = items_list[0].get("description", title) if items_list else title

    with ThreadPoolExecutor(max_workers=8) as pool:
        future_sup = pool.submit(search_real_suppliers_web, search_basis)
        future_docs = [pool.submit(_fetch_single_doc, d) for d in sorted_docs]
        live_suppliers = future_sup.result()
        docs_text = "".join(f.result() for f in future_docs)

    return (
        f"Номер тендера: {data.get('tenderID')}\n"
        f"Замовник: {data.get('procuringEntity', {}).get('name', 'Невідомо')}\n"
        f"Назва: {title}\n"
        f"Опис: {data.get('description', '')}\n"
        f"Бюджет замовника: {val.get('amount', 0)} {val.get('currency', 'UAH')} ({vat})\n"
        f"Кінцевий строк подання пропозицій: {end_date}\n"
        f"Період уточнень до: {enq_date}\n\n"
        f"ПОЗИЦІЇ ЗАКУПІВЛІ:\n{items_text}\n"
        f"ЖИВИЙ ПОШУК ПОСТАЧАЛЬНИКІВ В УКРАЇНІ:\n{live_suppliers or 'Не знайдено через швидкий пошук'}\n\n"
        f"ПОВНИЙ ТЕКСТ ТЕНДЕРНОЇ ДОКУМЕНТАЦІЇ ТА ДОГОВОРУ:\n{docs_text[:45000]}"
    )

def call_openrouter_sync(system_text: str, user_text: str, max_out: int = 2500, use_paid_claude: bool = True) -> str:
    if not OPENROUTER_API_KEY:
        return ""
    models = (
        ("anthropic/claude-sonnet-4", "google/gemini-2.5-pro", "qwen/qwen-2.5-72b-instruct:free")
        if use_paid_claude else
        ("qwen/qwen-2.5-72b-instruct:free", "meta-llama/llama-3.3-70b-instruct:free")
    )
    headers = {"Authorization": f"Bearer {OPENROUTER_API_KEY}", "Content-Type": "application/json"}
    or_url = f"{SCHEME}openrouter.ai/api/v1/chat/completions"
    for m in models:
        try:
            payload = {
                "model": m,
                "messages": [{"role": "system", "content": system_text}, {"role": "user", "content": user_text}],
                "temperature": 0.1,
                "max_tokens": max_out,
            }
            r = requests.post(or_url, json=payload, headers=headers, timeout=45)
            if r.status_code == 200:
                choices = r.json().get("choices") or list()
                if choices:
                    txt = choices[0].get("message", {}).get("content", "")
                    if txt.strip():
                        return txt
        except Exception:
            continue
    return ""

async def ask_ai(prompt: str, test_mode: bool = False, sys_override: str = None) -> str:
    sys_prompt = sys_override or SYSTEM_PROMPT

    if OPENROUTER_API_KEY and not test_mode:
        or_ans = await asyncio.to_thread(call_openrouter_sync, sys_prompt, prompt, 2500, True)
        if or_ans and or_ans.strip():
            return or_ans

    for model in ("openai/gpt-oss-120b", "qwen/qwen3-32b", "llama-3.1-8b-instant"):
        try:
            chat_completion = await groq_client.chat.completions.create(
                messages=[{"role": "system", "content": sys_prompt}, {"role": "user", "content": prompt}],
                model=model,
                temperature=0.1,
                max_tokens=2200,
            )
            ans = chat_completion.choices[0].message.content
            if ans and ans.strip():
                return ans
        except Exception:
            continue

    return "⏳ Все модели сейчас заняты. Повторите запрос через 20 секунд."

async def generate_docs_docx(tender_context: str, user_msg: str, test_mode: bool = False) -> bytes:
    today_str = datetime.date.today().strftime("%d.%m.%Y")
    doc_prompt = (
        f"Ти — професійний тендерний юрист України (ЗУ «Про публічні закупівлі», Постанова КМУ № 1178).\n"
        f"Склади ПОВНИЙ ІНДИВІДУАЛЬНИЙ ПАКЕТ ДОКУМЕНТІВ українською мовою строго за вимогами та додатками цього конкретного тендера.\n\n"
        f"БАЗОВІ РЕКВІЗИТИ УЧАСНИКА:\n{COMPANY_PROFILE}\n\n"
        f"ДОДАТКОВІ ВКАЗІВКИ КОРИСТУВАЧА (якщо вказано інший ФОП/ТОВ — використай його):\n{user_msg}\n\n"
        f"ПОВНИЙ ТЕКСТ ТЕНДЕРА ТА ТЕНДЕРНОЇ ДОКУМЕНТАЦІЇ:\n{tender_context[:35000]}\n\n"
        f"ІНСТРУКЦІЯ З ОФОРМЛЕННЯ:\n"
        f"1. Вивчи всі Додатки та вимоги ТД цього замовника. Склади УСІ довідки, листи та таблиці, які замовник вимагає скласти у довільній формі або за формою додатка (включаючи: довідку за п. 47 Постанови №1178, гарантійний лист про країну походження/санкції РФ-РБ-Іран та локалізацію, лист-згоду з проєктом договору та техвимогами, технічну специфікацію/пропозицію та інші спеціальні довідки, якщо замовник їх вимагає у ТД).\n"
        f"2. Кожен окремий документ розділяй рядком ===НОВИЙ_ДОКУМЕНТ===. У кожному документі став шапку на Замовника, вихідний № та дату {today_str}, заголовок, текст/таблицю та підпис Учасника.\n"
        f"3. Останнім розділом (після ===НОВИЙ_ДОКУМЕНТ===) додай «ЧЕК-ЛИСТ ДЛЯ ЗАВАНТАЖЕННЯ НА МАЙДАНЧИК»: чіткий список, які ще скани потрібно прикріпити до тендера (Витяг з ЄДР, сертифікати якості на товар, аналогічні договори тощо) та на що звернути увагу, щоб пропозицію не відхилили."
    )

    raw_text = ""
    if OPENROUTER_API_KEY and not test_mode:
        raw_text = await asyncio.to_thread(call_openrouter_sync, "Ти елітний тендерний юрист України.", doc_prompt, 4096, True)

    if not raw_text.strip():
        for model in ("openai/gpt-oss-120b", "qwen/qwen3-32b", "llama-3.1-8b-instant"):
            try:
                resp = await groq_client.chat.completions.create(
                    messages=[{"role": "user", "content": doc_prompt}],
                    model=model,
                    temperature=0.1,
                    max_tokens=3500,
                )
                raw_text = resp.choices[0].message.content or ""
                if raw_text.strip():
                    break
            except Exception:
                continue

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
