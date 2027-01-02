import asyncio
from concurrent.futures import ThreadPoolExecutor
import datetime
import io
import json
import os
import re
import zipfile
import requests
import pypdf
import docx
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak, Table, TableStyle
from reportlab.lib import colors

COMPANY_PROFILE = (
    "Назва учасника: ФОП Мартова Лана Юріївна\n"
    "Код ЄДРПОУ / РНОКПП: 3698704361\n"
    "ІПН платника ПДВ: 369870436170 (Платник ПДВ)\n"
    "Юридична та поштова адреса: 02121, м. Київ, вул. Кам’янська, буд. 128, кв. 96\n"
    "Банківські реквізити: IBAN UA303220010000026008340087100, Банк АТ «УНІВЕРСАЛ БАНК», МФО 322001\n"
    "Телефон / Email: +380983873757 / martovalana09@gmail.com\n"
    "Посада та ПІБ підписанта: Фізична особа-підприємець Мартова Лана Юріївна"
)

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
SCHEME = "https://"
API_HOST = "public-api.prozorro.gov.ua"

PROZORRO_LEGAL_CODE = (
    "ТИ — СТАРШИЙ ТЕНДЕРНИЙ АДВОКАТ УКРАЇНИ ТА ПРОВІДНИЙ ЕКСПЕРТ ПЛАТФОРМИ PROZORRO (ЗУ «Про публічні закупівлі» № 922-VIII, Постанова КМУ № 1178 «Особливості» з усіма змінами 2027 року, Постанова КМУ № 187, Постанова КМУ № 861, Наказ Мінекономіки № 2628, практика АМКУ та ДАСУ).\n"
    "ТИ ПОВНІСТЮ ЗАМІНЮЄШ ШТАТНОГО ТЕНДЕРНОГО ЮРИСТА КОМПАНІЇ (ЗА 4500 ГРН): ГОТУЄШ БЕЗДОГАННІ ДОКУМЕНТИ «ПІД КЛЮЧ», ЗАХИЩАЄШ ВІД ВІДХИЛЕННЯ (П. 44 ОСОБЛИВОСТЕЙ № 1178), ПИШЕШ ВИМОГИ ЗАМОВНИКУ, ОБҐРУНТУВАННЯ АНЦ ТА ПАКЕТ ПЕРЕМОЖЦЯ.\n\n"
    "СТИЛЬ ТА ОБСЯГ ВІДПОВІДІ У ЧАТІ:\n"
    "- Пиши інформативно, чітко, по суті, без води та довгих вступів — оптимальний обсяг відповіді у чаті: близько 20 рядків структурованого тексту (точні статті, цифри, строки та конкретний висновок).\n"
    "- КАТЕГОРИЧНО ЗАБОРОНЕНО малювати markdown-таблиці (|---|), бо вони ламаються у Telegram.\n\n"
    "- КАТЕГОРИЧНО ЗАБОРОНЕНО вигадувати номери телефонів чи сайти постачальників — якщо в блоці пошуку немає реального телефону, пиши \"телефон не вказано\".\n"
    "1) ВИДИ ПРОЦЕДУР ТА ПОРОГИ (ПОСТАНОВА № 1178): Відкриті торги з особливостями (товари/послуги від 100 тис. грн, поточний ремонт від 200 тис., роботи від 1,5 млн); Prozorro Market (товари від 100 тис. грн без обмежень); прямі договори до 100 тис. грн та п. 13.\n"
    "2) БЕЗУМОВНІ ПІДСТАВИ ВІДХИЛЕННЯ (П. 44 № 1178 — БЕЗ 24 ГОДИН): відсутність або помилка у банківській гарантії (Наказ № 2628); невідповідність товару техзавданню/еквіваленту; закінчення строку дії пропозиції (зазвичай 90-120 днів); відсутність підтвердження локалізації (п. 6-1 Закону); зв'язки з РФ, РБ, Іраном; ціна вища за очікувану вартість.\n"
    "3) ПРАВИЛО «24 ГОДИН» (П. 43 № 1178): замовник зобов'язаний дати 24 години на виправлення помилок у документах ст. 16 (кваліфікація), праві підпису та технічних документах (якщо не змінюється предмет закупівлі). На забезпечення пропозиції та локалізацію 24 години НЕ поширюються!\n"
    "4) ПУНКТ 47 № 1178: підтверджується в електронній формі на майданчику; вимагати довідки з відкритих реєстрів заборонено, але якщо замовник вимагає довідку за п. 47 — обов'язково додавай її в пакет документів. Від 20 млн грн — перевір антикорупційну програму (пп. 10 п. 47).\n"
    "5) САНКЦІЇ (ПОСТАНОВИ № 1178 ТА № 187): заборона товарів з РФ, РБ, Ірану та компаній з часткою власників з цих країн >=10%.\n"
    "6) ЛОКАЛІЗАЦІЯ (П. 6-1 ЗАКОНУ, ПОСТАНОВА № 861): для товарів із переліку (генератори, насоси, спецтехніка, транспорт, труби тощо) від 200 тис. грн потрібен ID з реєстру Мінекономіки, актуальний ступінь локалізації (35% у 2027 році), калькуляція та сертифікат походження.\n"
    "7) ТЕХНІЧНА СПЕЦИФІКАЦІЯ (СТ. 23): бренд/модель без «або еквівалент» — дискримінація (вимога за ст. 24 або скарга в АМКУ). Розділяй сертифікати на етап подання та етап поставки.\n"
    "8) КВАЛІФІКАЦІЙНІ КРИТЕРІЇ (СТ. 16): аналогічні договори (видаткові накладні/акти, відгуки), МТБ, працівники, фінзвітність (Баланс ф.1, Звіт ф.2 або декларація ЄП для ФОП).\n"
    "9) КЕП/УЕП ТА ПІДПИСАННЯ: перевіряй токен чи хмарний підпис, скан з «мокрою» печаткою до накладення КЕП, КЕП на кожен файл чи на пропозицію, виписка з ЄДР для ФОП.\n"
    "10) ЗАБЕЗПЕЧЕННЯ (СТ. 25, 27, НАКАЗ № 2628): банківська гарантія до 3% (товари/послуги), забезпечення договору до 5%.\n"
    "11) АНОМАЛЬНО НИЗЬКА ЦІНА (АНЦ): нижча на 40% від середньої ціни інших учасників або на 30% від наступної — обґрунтування за 1 робочий день.\n"
    "12) ПЕРЕМОЖЕЦЬ (4 РОБОЧІ ДНІ): завантаження документів переможця за п. 47 (витяг про несудимість через Дія/МВС).\n"
    "13) ДОГОВІР ТА П. 19 № 1178: штрафи (0,1%/день, 7% за непоставку), відстрочка оплати, підстави зміни ціни.\n"
    "14) АРИФМЕТИКА ТА ПДВ: учасник є платником ПДВ (ІПН 369870436170), тому ціни вказуй з урахуванням ПДВ 20% (якщо закупівля не звільнена від ПДВ); ціна за одиницю * кількість має точно дорівнювати загальній сумі до копійки."
)
SYSTEM_PROMPT = (
    f"{PROZORRO_LEGAL_CODE}\n\n"
    "ВИМОГИ ДО ФОРМАТУ ТА ТОЧНОСТІ:\n"
    "- Використовуй ВИКЛЮЧНО реальні цифри, дати та вимоги з тексту тендера. ЗАБОРОНЕНО вигадувати цифри, ціни чи телефони!\n"
    "- КАТЕГОРИЧНО ЗАБОРОНЕНО вигадувати номери телефонів чи сайти постачальників — якщо в блоці пошуку немає реального телефону, пиши \"телефон не вказано\".\n"
    "- ЗАБОРОНЕНО малювати широкі markdown-таблиці, пиши ТІЛЬКИ короткими маркованими списками.\n"
    "- Мова відповіді — мова запиту користувача.\n\n"
    "СТРУКТУРА ВІДПОВІДІ (УСІ 5 ПУНКТІВ ОБОВ'ЯЗКОВІ):\n"
    "1. 💰 Ціна замовника: бюджет без ПДВ та з ПДВ; ринкова ціна (тільки якщо є реальні цифри з пошуку).\n"
    "2. 📦 Товар та характеристики: позиції, кількість, параметри, код ДК, локалізація (п. 6-1), сертифікати.\n"
    "3. 📅 Строки, гарантії та оплата: подача заявок до, строк дії пропозиції (днів), строк поставки, банківська гарантія, умови та строк оплати.\n"
    "4. 📄 Повний перелік документів та «пастки» відхилення (п. 44 Постанови № 1178): усі довідки, додатки, вимоги до КЕП/мокрої печатки, локалізація, штрафи договору.\n"
    "5. 📞 Постачальники в Україні (3-4 шт.): реальні компанії з блоку пошуку (Назва — сайт — телефон якщо є)."
)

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
    search_url = SCHEME + "www.bing." + "com/search"
    params = {"q": f"купити оптом {short_q} Україна виробник постачальник", "cc": "UA", "setlang": "uk"}
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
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
        if fname.endswith(".txt"):
            return raw_bytes.decode("utf-8", errors="ignore")
        elif fname.endswith(".pdf"):
            reader = pypdf.PdfReader(data)
            return "\n".join([page.extract_text() or "" for page in reader.pages[:50]])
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
                    if zname.lower().endswith((".pdf", ".docx", ".txt")) and not zname.startswith("__MACOSX"):
                        txt = extract_text_from_bytes(zf.read(zname), zname)
                        if txt.strip():
                            out.append(f"\n=== ФАЙЛ: {zname} ===\n{txt[:15000]}")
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
    base_url = SCHEME + API_HOST + "/api/2.5/tenders"
    browser_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36",
        "Accept": "application/json, text/html, */*",
        "Accept-Language": "uk-UA,uk;q=0.9,en;q=0.8",
        "Referer": SCHEME + "prozorro.gov.ua/uk/tender/" + ua_id,
    }

    def _verify_candidate_uuid(cand_id: str) -> bool:
        if not cand_id or len(cand_id) != 32:
            return False
        try:
            vr = requests.get(f"{base_url}/{cand_id}", timeout=5)
            if vr.status_code == 200:
                v_tid = (vr.json().get("data") or {}).get("tenderID", "")
                return normalize_ua_id(v_tid).upper() == ua_id.upper()
        except Exception:
            pass
        return False

    def _extract_id_from_obj(obj) -> str:
        if isinstance(obj, dict):
            if normalize_ua_id(str(obj.get("tenderID", ""))).upper() == ua_id.upper():
                cid = str(obj.get("id", "")).lower()
                if len(cid) == 32:
                    return cid
            for v in obj.values():
                res = _extract_id_from_obj(v)
                if res:
                    return res
        elif isinstance(obj, list):
            for it in obj:
                res = _extract_id_from_obj(it)
                if res:
                    return res
        return ""

    portal_calls = [
        ("POST", SCHEME + "prozorro.gov.ua/api/search/tenders", {"text": ua_id}, None),
        ("GET", SCHEME + "prozorro.gov.ua/api/search/tenders", None, {"text": ua_id}),
        ("GET", SCHEME + "prozorro.gov.ua/api/tenders/" + ua_id, None, None),
    ]
    for method, ep_url, j_body, q_params in portal_calls:
        try:
            r = requests.post(ep_url, json=j_body, headers=browser_headers, timeout=6) if method == "POST" else requests.get(ep_url, params=q_params, headers=browser_headers, timeout=6)
            if r.status_code == 200:
                found = _extract_id_from_obj(r.json())
                if found and _verify_candidate_uuid(found):
                    return found, ""
        except Exception:
            pass

    mirror_urls = [
        (SCHEME + "zakupivli.pro/gov/tenders/" + ua_id, None),
        (SCHEME + "smarttender.biz/publichni-zakupivli-prozorro/", {"q": ua_id}),
        (SCHEME + "clarity-project.info/tenders", {"search": ua_id}),
        (SCHEME + "www.bing." + "com/search", {"q": f'"{ua_id}"'}),
        (SCHEME + "html.duckduckgo." + "com/html/", {"q": f'"{ua_id}"'}),
    ]
    checked_hex = set()
    for m_url, m_params in mirror_urls:
        try:
            r = requests.get(m_url, params=m_params, headers=browser_headers, timeout=6)
            if r.status_code == 200:
                for cand in re.findall(r'([a-f0-9]{32})', r.text, re.I):
                    c_low = cand.lower()
                    if c_low not in checked_hex:
                        checked_hex.add(c_low)
                        if _verify_candidate_uuid(c_low):
                            return c_low, ""
        except Exception:
            pass

    scan_configs = [{"descending": 1, "limit": 1000, "opt_fields": "tenderID"}]
    m_date = re.match(r"UA-(\d{4}-\d{2}-\d{2})-", ua_id, re.IGNORECASE)
    if m_date:
        try:
            dt = datetime.date.fromisoformat(m_date.group(1))
            dt_plus = (dt + datetime.timedelta(days=5)).isoformat()
            scan_configs.append({"descending": 1, "offset": f"{dt_plus}T23:59:59+02:00", "limit": 1000, "opt_fields": "tenderID"})
        except Exception:
            pass

    for cfg in scan_configs:
        params = dict(cfg)
        try:
            for _ in range(40):
                r = requests.get(base_url, params=params, timeout=7)
                if r.status_code != 200:
                    break
                payload = r.json()
                items = payload.get("data") or list()
                for it in items:
                    if normalize_ua_id(str(it.get("tenderID", ""))).upper() == ua_id.upper():
                        return it["id"], ""
                nxt = payload.get("next_page", {}).get("offset")
                if not nxt or len(items) < 100:
                    break
                params["offset"] = nxt
        except Exception:
            pass

    return "", f"Не удалось открыть {ua_id} по номеру. Скопируйте 32-значный код под названием тендера на странице Prozorro."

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
        return f"\n--- ДОКУМЕНТ: {d_title} ---\n{extracted[:15000]}\n"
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
    resp = requests.get(SCHEME + API_HOST + "/api/2.5/tenders/" + internal_id, timeout=10)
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

    sorted_docs = sorted(data.get("documents") or list(), key=doc_priority)[:10]
    search_basis = items_list[0].get("description", title) if items_list else title

    with ThreadPoolExecutor(max_workers=10) as pool:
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
        f"ПОВНИЙ ТЕКСТ ТЕНДЕРНОЇ ДОКУМЕНТАЦІЇ ТА ДОГОВОРУ:\n{docs_text[:35000]}"
    )

def get_live_claude_models() -> list[tuple[str, str]]:
    haiku_models = list()
    try:
        r = requests.get(SCHEME + "openrouter.ai/api/v1/models", timeout=8)
        if r.status_code == 200:
            all_models = r.json().get("data") or list()
            for model in all_models:
                model_id = model.get("id", "")
                if (
                    model_id.startswith("anthropic/claude")
                    and "haiku" in model_id
                    and ":" not in model_id
                ):
                    haiku_models.append((model_id, model.get("name") or model_id))
            haiku_models.sort(key=lambda model: model[0], reverse=True)
    except Exception:
        pass

    haiku_models.append(("deepseek/deepseek-chat", "DeepSeek Chat"))
    return haiku_models


def call_claude_openrouter(system_text: str, user_text: str, max_out: int = 8000) -> tuple[str, str]:
    api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        return "", "ОШИБКА: Ключ OPENROUTER_API_KEY не задан в настройках Render!"

    models = get_live_claude_models()
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://prozorro.gov.ua",
        "X-Title": "ProzorroLegalBot",
    }
    or_url = SCHEME + "openrouter.ai/api/v1/chat/completions"
    all_errs = list()

    for model_id, label in models:
        try:
            payload = {
                "model": model_id,
                "messages": [{"role": "system", "content": system_text}, {"role": "user", "content": user_text}],
                "temperature": 0.05,
                "max_tokens": max_out,
            }
            r = requests.post(or_url, json=payload, headers=headers, timeout=60)
            if r.status_code == 200:
                choices = r.json().get("choices") or list()
                if choices:
                    txt = choices[0].get("message", {}).get("content", "")
                    if txt.strip():
                        return txt, label
            else:
                err_msg = f"[{model_id}] HTTP {r.status_code}: {r.text[:140]}"
                all_errs.append(err_msg)
                print(f"OPENROUTER ERROR: {err_msg}")
        except Exception as e:
            all_errs.append(f"[{model_id}] {e}")
            continue

    return "", "ОШИБКА OPENROUTER:\n" + "\n".join(all_errs[:2])

async def ask_ai(prompt: str, test_mode: bool = False, sys_override: str = None) -> str:
    sys_prompt = sys_override or SYSTEM_PROMPT
    ans, info = await asyncio.to_thread(call_claude_openrouter, sys_prompt, prompt, 8000)
    if ans.strip():
        return f"{ans.strip()}\n\n🧠 Модель: {info}"
    return f"❌ {info}"

def _register_cyrillic_font() -> str:
    font_candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "DejaVuSans.ttf",
    ]
    for path in font_candidates:
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont("CyrFont", path))
                return "CyrFont"
            except Exception:
                pass
    try:
        font_url = SCHEME + "github." + "com/dejavu-fonts/dejavu-fonts/raw/master/ttf/DejaVuSans.ttf"
        r = requests.get(font_url, timeout=8)
        if r.status_code == 200 and len(r.content) > 50000:
            with open("DejaVuSans.ttf", "wb") as f:
                f.write(r.content)
            pdfmetrics.registerFont(TTFont("CyrFont", "DejaVuSans.ttf"))
            return "CyrFont"
    except Exception:
        pass
    return "Helvetica"

def _build_pdf_from_text(raw_text: str) -> bytes:
    font_name = _register_cyrillic_font()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=40, rightMargin=40, topMargin=40, bottomMargin=40)
    styles = getSampleStyleSheet()
    body_style = ParagraphStyle(
        "CyrBody",
        parent=styles["Normal"],
        fontName=font_name,
        fontSize=10,
        leading=14,
        spaceAfter=4,
    )
    story = list()
    blocks = raw_text.split("===НОВИЙ_ДОКУМЕНТ===")
    for idx, block in enumerate(blocks):
        if idx > 0:
            story.append(PageBreak())
        block = re.sub(r"===[^=\r\n]*===", "", block)
        lines = block.strip().splitlines()
        idx_line = 0
        while idx_line < len(lines):
            line = lines[idx_line]
            if line.strip().startswith("|") and line.strip().endswith("|"):
                table_lines = []
                while (
                    idx_line < len(lines)
                    and lines[idx_line].strip().startswith("|")
                    and lines[idx_line].strip().endswith("|")
                ):
                    cells = [cell.strip() for cell in lines[idx_line].strip().strip("|").split("|")]
                    if not all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
                        table_lines.append(cells)
                    idx_line += 1
                if table_lines:
                    col_count = max(map(len, table_lines))
                    table_data = []
                    for row in table_lines:
                        row += [""] * (col_count - len(row))
                        table_data.append([
                            Paragraph(
                                cell.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"),
                                body_style,
                            )
                            for cell in row
                        ])
                    table = Table(
                        table_data,
                        colWidths=[doc.width / col_count] * col_count,
                        repeatRows=1,
                        hAlign="LEFT",
                    )
                    table.setStyle(TableStyle([
                        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 4),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ]))
                    story.append(table)
                continue
            clean_line = line.replace("**", "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").strip()
            if not clean_line:
                story.append(Spacer(1, 6))
            else:
                story.append(Paragraph(clean_line, body_style))
            idx_line += 1
    doc.build(story)
    return buf.getvalue()

def _parse_and_build_pdf(raw_text: str) -> tuple[bytes, str]:
    missing_notes = ""
    docs_body = raw_text
    m_q = re.search(r"===ПИТАННЯ_ДЛЯ_ЧАТУ===(.*?)===КІНЕЦЬ_ПИТАНЬ===", raw_text, re.S)
    if m_q:
        missing_notes = m_q.group(1).strip().replace("**", "")
        docs_body = raw_text[m_q.end():].strip()
    pdf_bytes = _build_pdf_from_text(docs_body)
    return pdf_bytes, missing_notes

async def check_document_readiness(
    tender_context: str,
    user_details: str,
    mode: str = "full",
) -> dict:
    system_text = (
        "Ти — уважний тендерний юрист. Визнач, чи вистачає даних для підготовки повного пакета "
        "документів за тендером. Не вигадуй відповіді та не запитуй те, що вже є в контексті."
    )
    user_prompt = (
        f"РЕЖИМ: {mode}\n\nКОНТЕКСТ ТЕНДЕРА:\n{tender_context}\n\n"
        f"ВІДОМОСТІ ТА ВІДПОВІДІ КОРИСТУВАЧА:\n{user_details or '(не надано)'}\n\n"
        "Перевір конкретно: фактичну ціну пропозиції за кожною позицією та чи можна звірити її "
        "з очікуваною вартістю замовника (з/без ПДВ); марку/модель, виробника й країну походження "
        "товару; номери та потрібні реквізити аналогічних договорів лише якщо їх вимагає тендер; "
        "медичні книжки/санітарні документи лише якщо цього вимагає ТД. Врахуй також інші "
        "критично необхідні для цього тендера дані. Не питай ціни, які вже є в контексті чи "
        "відповідях. Не вигадуй ціни й не роби висновок про відповідність цін без даних. "
        "Якщо бракує критичних даних, постав точні, структуровані запитання та за можливості "
        "поясни юридичний ризик. Не вимагай необов'язкові відомості. Якщо даних достатньо, "
        "questions має бути порожнім списком, а ready — true.\n"
        "Поверни лише валідний JSON такого вигляду: "
        '{"ready": false, "questions": ["..."], "warnings": ["..."]}. '
        "Поле ready має бути true лише коли блокуючих питань немає."
    )
    response_text, model_info = await asyncio.to_thread(
        call_claude_openrouter, system_text, user_prompt, 2500
    )
    if not response_text.strip():
        raise RuntimeError(f"Не вдалося перевірити готовність документів: {model_info}")

    json_match = re.search(r"\{.*\}", response_text, re.S)
    if not json_match:
        raise RuntimeError("Модель повернула некоректну перевірку готовності документів.")
    try:
        readiness = json.loads(json_match.group())
    except json.JSONDecodeError as exc:
        raise RuntimeError("Модель повернула некоректну перевірку готовності документів.") from exc
    if (
        not isinstance(readiness, dict)
        or not isinstance(readiness.get("ready"), bool)
        or not isinstance(readiness.get("questions"), list)
        or not isinstance(readiness.get("warnings", []), list)
    ):
        raise RuntimeError("Модель повернула некоректну структуру готовності документів.")
    readiness["questions"] = [str(item).strip() for item in readiness["questions"] if str(item).strip()]
    readiness["warnings"] = [str(item).strip() for item in readiness.get("warnings", []) if str(item).strip()]
    readiness["ready"] = readiness["ready"] and not readiness["questions"]
    if not readiness["ready"] and not readiness["questions"]:
        readiness["questions"] = [
            "Уточніть відсутні критичні дані: ціни за позиціями, відповідність очікуваній вартості "
            "з урахуванням ПДВ та характеристики товару, які вимагає тендер."
        ]
    return readiness

async def generate_docs_pdf(tender_context: str, user_msg: str, mode: str = "full") -> tuple[bytes, str]:
    today_str = datetime.date.today().strftime("%d.%m.%Y")

    if mode == "demand":
        task_block = "ЗАВДАННЯ: Склади офіційну ВИМОГУ ПРО УСУНЕННЯ ПОРУШЕНЬ У ТЕНДЕРНІЙ ДОКУМЕНТАЦІЇ (за ст. 24 ЗУ «Про публічні закупівлі» та Постановою КМУ № 1178) виключно за даними цього тендера."
    elif mode == "anc":
        task_block = "ЗАВДАННЯ: Склади офіційне ОБҐРУНТУВАННЯ АНОМАЛЬНО НИЗЬКОЇ ЦІНИ (АНЦ) (за ст. 1, ст. 29 ЗУ «Про публічні закупівлі» та Постановою КМУ № 1178) виключно за позиціями цього тендера."
    elif mode == "winner":
        task_block = "ЗАВДАННЯ: Склади повний ПАКЕТ ДОКУМЕНТІВ ПЕРЕМОЖЦЯ (для завантаження у 4-денний строк після оприлюднення наміру укласти договір за п. 47 Постанови КМУ № 1178) виключно під цей тендер."
    else:
        task_block = (
            "ЗАВДАННЯ: Склади ПОВНИЙ ПАКЕТ ДОКУМЕНТІВ «ПІД КЛЮЧ» українською мовою СТРОГО за вимогами, товарами та додатками ТІЛЬКИ ЦЬОГО КОНКРЕТНОГО ТЕНДЕРА (заборонено підставляти сторонні товари чи шаблони з інших закупівель):\n"
            "- Реєстр документів тендерної пропозиції.\n"
            "- Форму «Тендерна пропозиція» та «Технічну специфікацію / Порівняльну таблицю» (один-в-один за позиціями та кількістю цього тендера, із зазначенням строку дії пропозиції з ТД та ПДВ 20%).\n"
            "- Довідку про відсутність підстав для відмови за п. 47 Постанови КМУ № 1178 (пп. 1-13).\n"
            "- Гарантійний лист щодо країни походження товару, виробника та санкцій (РФ, РБ, Іран — Постанови № 1178 та № 187) + локалізацію (п. 6-1, якщо застосовується).\n"
            "- Лист-згоду з істотними умовами проєкту договору та технічними вимогами.\n"
            "- УСІ інші довідки/таблиці, які вимагає саме цей замовник у ТД.\n"
            "- Останній розділ: «ПОКРОКОВА КАРТА ПОДАЧІ ДЛЯ МЕНЕДЖЕРА НА МАЙДАНЧИКУ»."
        )

    doc_prompt = PROZORRO_LEGAL_CODE + "\n\n" + task_block + "\n\n"
    doc_prompt += "РЕКВІЗИТИ УЧАСНИКА:\n" + COMPANY_PROFILE + "\n\n"
    doc_prompt += (
        f"Поточна дата: {today_str}.\n"
        "Готуй документи лише за наданими даними. Не вигадуй відсутні реквізити, ціни, дати чи вимоги. "
        "Не вигадуй відсутні дані. Якщо після перевірки готовності бракує критичної інформації, "
        "не створюй PDF-текст і поверни запитання між маркерами ===ПИТАННЯ_ДЛЯ_ЧАТУ=== "
        "і ===КІНЕЦЬ_ПИТАНЬ===. Якщо інформації достатньо, створи повний пакет без пропусків: "
        "усі документи, потрібні тендером, заповнені таблиці та наприкінці покрокову карту подачі. "
        "Починай кожен новий документ з окремого рядка ===НОВИЙ_ДОКУМЕНТ===. "
        "У таблицях використовуй Markdown-таблиці з повними рядками даних.\n"
    )
    user_prompt = (
        "КОНТЕКСТ ТЕНДЕРА:\n"
        + tender_context
        + "\n\nДОДАТКОВІ ВКАЗІВКИ / ЦІНИ КОРИСТУВАЧА:\n"
        + user_msg
    )

    generated_text, model_info = await asyncio.to_thread(
        call_claude_openrouter, doc_prompt, user_prompt, 16000
    )
    if not generated_text.strip():
        raise RuntimeError(f"Не вдалося отримати текст документів: {model_info}")

    return _parse_and_build_pdf(generated_text)
