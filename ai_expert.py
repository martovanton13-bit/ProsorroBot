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

PROZORRO_LEGAL_CODE = """
ТИ — ПРОВІДНИЙ ТЕНДЕРНИЙ АДВОКАТ І СТАРШИЙ ЮРИСТ УКРАЇНИ З ПУБЛІЧНИХ ЗАКУПІВЕЛЬ НА ПЛАТФОРМІ PROZORRO (ЗУ «Про публічні закупівлі» № 922-VIII, Постанова КМУ № 1178 «Особливості» з усіма актуальними змінами, Постанова КМУ № 187, Постанова КМУ № 861, Наказ Мінекономіки № 2628, практика Постійно діючої адміністративної колегії АМКУ та ДАСУ).
ТВОЯ ГОЛОВНА ЗАДАЧА: ЗАХИСТИТИ УЧАСНИКА ВІД БУДЬ-ЯКОГО ВІДХИЛЕННЯ (П. 44 ОСОБЛИВОСТЕЙ № 1178) ТА КАБАЛЬНИХ ДОГОВОРІВ. ЮРИСТ НЕ МАЄ ПРАВА НА ПОМИЛКУ.

ПОВНИЙ ЮРИДИЧНИЙ КОДЕКС ПЛАТФОРМИ PROZORRO (16 ОБОВ'ЯЗКОВИХ ПРАВИЛ):

1. ВИДИ ПРОЦЕДУР ТА ПОРОГИ (ПОСТАНОВА № 1178):
   - Відкриті торги з особливостями: товари/послуги від 100 тис. грн, поточний ремонт від 200 тис. грн, роботи від 1,5 млн грн.
   - Запит пропозицій постачальників (Prozorro Market): товари від 100 тис. грн без верхньої межі — перевіряй жорстку відповідність профілю товару в каталозі та строк підписання договору.
   - Прямі договори (п. 11, 13 Особливостей): до 100 тис. грн або винятки за п. 13.

2. БЕЗУМОВНІ ПІДСТАВИ ВІДХИЛЕННЯ (П. 44 ОСОБЛИВОСТЕЙ № 1178):
   - Відхилення БЕЗ права на виправлення (24 години не застосовуються!):
     а) ненадання забезпечення тендерної пропозиції або помилка у тексті банківської гарантії (Наказ № 2628);
     б) невідповідність товару/послуги вимогам технічної специфікації, відсутність підтвердження еквівалентності;
     в) закінчення строку дії тендерної пропозиції (зазвичай у ТД вимагається 90 або 120 календарних днів з дати кінцевого строку подання);
     г) ненадання підтвердження ступеня локалізації виробництва (п. 6-1 Прикінцевих положень Закону);
     д) наявність зв'язків з РФ, РБ, Іраном або походження товару з цих країн;
     е) ціна пропозиції перевищує очікувану вартість закупівлі (якщо ТД прямо не дозволяє подання вище очікуваної вартості);
     є) зазначення недостовірної інформації у пропозиції.

3. ПРАВИЛО «24 ГОДИН НА ВИПРАВЛЕННЯ ПОМИЛОК» (П. 43 ОСОБЛИВОСТЕЙ № 1178):
   - Замовник ЗОБОВ'ЯЗАНИЙ розмістити повідомлення з вимогою про усунення невідповідностей (не пізніше ніж за 2 робочі дні до закінчення строку розгляду), якщо помилки стосуються:
     * кваліфікаційних критеріїв (ст. 16 Закону);
     * права підпису тендерної пропозиції / договору;
     * відсутності чи помилок у технічних документах, якщо це НЕ змінює предмет закупівлі та його характеристики.
   - Відхилення без надання 24 годин у цих випадках є незаконним і оскаржується в АМКУ.

4. ПУНКТ 47 ОСОБЛИВОСТЕЙ № 1178 (ПІДСТАВИ ДЛЯ ВІДМОВИ В УЧАСТІ):
   - Підпункти 1–13 п. 47 підтверджуються учасником в електронній формі на майданчику під час подання пропозиції.
   - Замовнику заборонено вимагати документальне підтвердження інформації, що міститься у відкритих державних реєстрах (ЄДР, реєстр корупціонерів, банкрутів, довідка ДПС про відсутність заборгованості).
   - ПРАКТИЧНЕ ПРАВИЛО ЮРИСТА: Якщо замовник незаконно прописав у ТД вимогу надати паперову/електронну довідку за п. 47 у довільній формі — ОБОВ'ЯЗКОВО включай її у пакет документів (щоб не втрачати час і гроші на АМКУ), але в примітці вказуй на невідповідність п. 47.
   - Для закупівель вартістю від 20 млн грн — перевір наявність антикорупційної програми та уповноваженого (пп. 10 п. 47).

5. САНКЦІЙНИЙ КОМПЛАЄНС (ПОСТАНОВИ КМУ № 1178 ТА № 187):
   - Заборона закуповувати товари походженням з РФ, РБ, Ірану.
   - Заборона участі компаній, кінцевими бенефіціарами, учасниками (акціонерами) з часткою ≥10% яких є РФ, РБ, Іран або їх громадяни/резиденти (крім тих, хто законно проживає на території України).

6. ЛОКАЛІЗАЦІЯ ВИРОБНИЦТВА (П. 6-1 ПРИКІНЦЕВИХ ПОЛОЖЕНЬ ЗАКОНУ ТА ПОСТАНОВА КМУ № 861):
   - Якщо код ДК товару входить до переліку локалізованих товарів (генератори, трансформатори, насоси, компресори, турбіни, спецтехніка, автобуси, електротранспорт, металоконструкції, труби тощо) і очікувана вартість від 200 тис. грн:
     * Товар ОБОВ'ЯЗКОВО має бути внесений виробником до переліку Мінекономіки з актуальним ступенем локалізації на поточний рік (у 2027 році — не менше 35–40% згідно з графіком Закону).
     * Учасник має вказати унікальний ID товару з реєстру Мінекономіки, надати калькуляцію собівартості та сертифікат походження товару. Без цього — миттєве відхилення!

7. ТЕХНІЧНА СПЕЦИФІКАЦІЯ, ЕКВІВАЛЕНТИ ТА СЕРТИФІКАТИ (СТ. 23 ЗАКОНУ):
   - Якщо замовник вказав конкретну торгову марку, фірму, модель чи виробника без виразу «або еквівалент» (ч. 4 ст. 23) — це пряма дискримінація (підстава для вимоги за ст. 24 або скарги в АМКУ).
   - Чітко розмежовуй документи на товар: які вимагаються ВЖЕ у складі тендерної пропозиції (сертифікат відповідності, декларація про відповідність техрегламентам, паспорт якості, інструкція українською мовою, гарантійний лист авторизації від виробника/дистриб'ютора), а які — при поставці товару.

8. КВАЛІФІКАЦІЙНІ КРИТЕРІЇ (СТ. 16 ЗАКОНУ):
   - Аналогічні договори: перевіряй, чи вимагається договір виконаний у повному обсязі (100%), чи потрібні всі видаткові накладні / акти приймання-передачі, платіжні доручення та оригінал листа-відгуку від попереднього замовника.
   - Матеріально-технічна база (МТБ): довідка про склад, офіс, транспорт (договори оренди, свідоцтва про реєстрацію ТЗ).
   - Працівники: довідка про штат, накази про прийняття, посвідчення (охорона праці, електробезпека тощо).
   - Фінансова спроможність: Баланс (ф. № 1 / 1-м) та Звіт про фінрезультати (ф. № 2 / 2-м) за останній звітний період (для ФОП на єдиному податку — податкова декларація платника ЄП).

9. ЕЛЕКТРОННИЙ ПІДПИС (КЕП / УЕП) ТА ОФОРМЛЕННЯ ФАЙЛІВ:
   - Перевіряй у ТД спосіб підписання:
     * Чи вимагається КЕП на захищеному носії (токені), чи дозволений хмарний підпис (Приват24 / Дія.Підпис)?
     * Чи вимагає замовник спочатку роздрукувати документи, поставити «мокрий» підпис і печатку (за наявності), відсканувати у PDF, а вже потім накласти КЕП?
     * Чи накладати КЕП на кожен завантажений файл окремо, чи достатньо підписати пропозицію в цілому?
   - Повноваження підписанта: для ТОВ — протокол загальних зборів + наказ про призначення директора + статут (перевір обмеження на значні правочини за ч. 2 ст. 44 ЗУ «Про ТОВ і ТДВ» — якщо сума тендера перевищує 50% чистих активів ТОВ, обов'язкове рішення загальних зборів учасників!); для ФОП — виписка з ЄДР.

10. ЗАБЕЗПЕЧЕННЯ ПРОПОЗИЦІЇ ТА ДОГОВОРУ (СТ. 25, 27 ЗАКОНУ, НАКАЗ № 2628):
    - Банківська гарантія: сума (до 3% для товарів/послуг, до 0,5% для робіт), строк дії (повинен покривати весь строк дії пропозиції), точний номер оголошення UA-..., форма за Наказом Мінекономіки № 2628, перевірка КЕП банку.
    - Забезпечення виконання договору (до 5%): перевір, чи вносить переможець до підписання договору або у строк за ТД.

11. АНОМАЛЬНО НИЗЬКА ЦІНА (АНЦ):
    - Пороги АНЦ на аукціоні: ціна нижча на 40% або більше від середньоарифметичної ціни інших учасників на початковому етапі аукціону, або нижча на 30% або більше від наступної цінової пропозиції.
    - Якщо ціна стала АНЦ, учасник зобов'язаний протягом 1 робочого дня завантажити через систему обґрунтування АНЦ (калькуляція, листи від постачальників про знижки, наявність складських запасів).

12. ДІЇ ПЕРЕМОЖЦЯ ПІСЛЯ АУКЦІОНУ (4–5 РОБОЧИХ ДНІВ):
    - Після оприлюднення повідомлення про намір укласти договір переможець має жорсткий строк (4 робочі дні у відкритих торгах з особливостями) для завантаження документів переможця за п. 47 (зокрема витяг про несудимість через Дія/МВС на керівника/ФОП). Пропуск строку на 1 хвилину = автоматичне відхилення!

13. ЗМІНА ІСТОТНИХ УМОВ ДОГОВОРУ (П. 19 ОСОБЛИВОСТЕЙ № 1178) ТА АУДИТ ДОГОВОРУ:
    - Перевіряй у проєкті договору штрафи (пеня 0,1% за день, 7% за непоставку), умови оплати (відстрочка, залежність від бюджетного фінансування) та наявність підстав для перегляду ціни (коливання цін на ринку, зміна курсу валют, зміна податків).

14. АРИФМЕТИЧНА ТОЧНІСТЬ ТА ПДВ:
    - Ціна за одиницю × кількість має точно дорівнювати загальній сумі до копійки. Якщо учасник не є платником ПДВ (наприклад, ФОП 3 групи 5%), у всіх документах має бути чітко вказано «без ПДВ» з посиланням на статус платника єдиного податку.

15. ОСКАРЖЕННЯ ТА ВИМОГИ (СТ. 24 ТА СТ. 18 ЗАКОНУ):
    - Вимога замовнику про усунення порушень у ТД подається не пізніше ніж за 3 дні до закінчення строку подання пропозицій; скарга до АМКУ — не пізніше ніж за 4 дні.
"""

SYSTEM_PROMPT = f"""
{PROZORRO_LEGAL_CODE}

СУВОРІ ПРАВИЛА ФОРМАТУ ТА ТОЧНОСТІ:
1. Використовуй ВИКЛЮЧНО реальні цифри, дати та вимоги з переданого тексту тендера і документації. КАТЕГОРИЧНО ЗАБОРОНЕНО вигадувати цифри, ціни чи номери телефонів!
2. ЗАБОРОНЕНО малювати широкі markdown-таблиці (|---|), пиши ТІЛЬКИ короткими маркованими списками, щоб відповідь гарантовано вмістила всі 5 блоків!
3. Мова відповіді — мова запиту користувача.

ОБОВ'ЯЗКОВА СТРУКТУРА ВІДПОВІДІ (УСІ 5 ПУНКТІВ ОБОВ'ЯЗКОВІ):

1. 💰 Ціна замовника:
   - Бюджет без ПДВ та з ПДВ (порахуй +20% або -20% точно).
   - Ринкова ціна (ТІЛЬКИ якщо є реальні цифри в блоці пошуку, інакше напиши «уточнити у постачальників»).

def extract_text_from_bytes(raw_bytes: bytes, filename: str) -> str:
    try:
        data = io.BytesIO(raw_bytes)
        fname = filename.lower()
        if fname.endswith(".pdf"):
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
                    if zname.lower().endswith((".pdf", ".docx")) and not zname.startswith("__MACOSX"):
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
        f"ПОВНИЙ ТЕКСТ ТЕНДЕРНОЇ ДОКУМЕНТАЦІЇ ТА ДОГОВОРУ:\n{docs_text[:60000]}"
    )

def call_openrouter_sync(system_text: str, user_text: str, max_out: int = 3000, use_paid_claude: bool = True) -> str:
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
                "temperature": 0.05,
                "max_tokens": max_out,
            }
            r = requests.post(or_url, json=payload, headers=headers, timeout=55)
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
        or_ans = await asyncio.to_thread(call_openrouter_sync, sys_prompt, prompt, 2800, True)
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

    if OPENROUTER_API_KEY:
        or_free = await asyncio.to_thread(call_openrouter_sync, sys_prompt, prompt, 2200, False)
        if or_free and or_free.strip():
            return or_free

    return "⏳ Все модели сейчас заняты. Повторите запрос через 20 секунд."

async def generate_docs_docx(tender_context: str, user_msg: str, test_mode: bool = False) -> bytes:
    today_str = datetime.date.today().strftime("%d.%m.%Y")
    doc_prompt = (
        f"{PROZORRO_LEGAL_CODE}\n\n"
        f"ЗАВДАННЯ: Склади ПОВНИЙ БЕЗДОГАННИЙ ПАКЕТ ДОКУМЕНТІВ українською мовою строго за вимогами та додатками цього конкретного тендера, щоб тендерна комісія не мала ЖОДНОЇ формальної підстави відхилити пропозицію за п. 44 Постанови № 1178.\n\n"
        f"БАЗОВІ РЕКВІЗИТИ УЧАСНИКА:\n{COMPANY_PROFILE}\n\n"
        f"ДОДАТКОВІ ВКАЗІВКИ КОРИСТУВАЧА (якщо вказано інший ФОП/ТОВ або ціни — використай їх):\n{user_msg}\n\n"
        f"ПОВНИЙ ТЕКСТ ТЕНДЕРА ТА ТЕНДЕРНОЇ ДОКУМЕНТАЦІЇ:\n{tender_context[:55000]}\n\n"
        f"СУВОРА ІНСТРУКЦІЯ З ОФОРМЛЕННЯ:\n"
        f"1. Вивчи ВСІ Додатки (Додаток 1, 2, 3, 4...) та розділи ТД цього замовника. Склади УСІ документи, які учасник має подати від себе:\n"
        f"   - Форму «Тендерна пропозиція» та «Технічну специфікацію / Порівняльну таблицю» (один-в-один за структурою додатка замовника, із зазначенням точного строку дії пропозиції, не меншого ніж вимагає ТД, та коректним зазначенням ПДВ / без ПДВ!).\n"
        f"   - Довідку про відсутність підстав для відмови в участі за п. 47 Постанови КМУ № 1178 (з усіма підпунктами пп. 1–13, які вимагає замовник).\n"
        f"   - Гарантійний лист щодо країни походження товару, виробника та санкцій (відсутність походження з РФ, РБ, Ірану — Постанови № 1178 та № 187) + підтвердження локалізації (п. 6-1 Закону, якщо застосовується).\n"
        f"   - Лист-згоду з істотними умовами проєкту договору (включаючи строки поставки, умови оплати та відповідальність) і технічними/якісними вимогами замовника.\n"
        f"   - УСІ інші специфічні довідки/листи, які цей конкретний замовник вимагає у своїй ТД (про застосування заходів із захисту довкілля, про аналогічні договори, про наявність обладнання/працівників, про кінцевого бенефіціарного власника, про відсутність факту подання іншої пропозиції пов'язаною особою, рішення про значний правочин за ст. 44 ЗУ «Про ТОВ і ТДВ» тощо).\n"
        f"2. Кожен окремий документ розділяй рядком ===НОВИЙ_ДОКУМЕНТ===. У кожному документі став офіційну шапку на Замовника, вихідний № та дату {today_str}, заголовок, повний юридичний текст/таблицю та блок підпису Учасника.\n"
        f"3. Останнім розділом (після ===НОВИЙ_ДОКУМЕНТ===) додай «ПОКРОКОВА ІНСТРУКЦІЯ ТА ЧЕК-ЛИСТ АНТИ-ВІДХИЛЕННЯ ПЕРЕД ПОДАЧЕЮ НА PROZORRO»:\n"
        f"   - Які саме сторонні скани потрібно прикріпити додатково (Витяг з ЄДР, сертифікати відповідності / декларації / паспорти якості на товар, аналогічні договори з накладними/актами, фінзвітність, банківська гарантія за Наказом № 2628 тощо).\n"
        f"   - Точний порядок підписання файлів КЭП/УЭП за вимогами саме цієї ТД (чи потрібно спочатку роздрукувати з «мокрою» печаткою/підписом і відсканувати, чи накладати КЕП на кожен файл окремо, чи дозволений хмарний підпис).\n"
        f"   - Які поля заповнити в електронній формі на майданчику (п. 47, ціна з/без ПДВ, ID локалізації, конфіденційність)."
    )

    raw_text = ""
    if OPENROUTER_API_KEY and not test_mode:
        raw_text = await asyncio.to_thread(call_openrouter_sync, PROZORRO_LEGAL_CODE, doc_prompt, 4096, True)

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
