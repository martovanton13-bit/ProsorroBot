import io
import os
import zipfile
import pypdf
import docx
from groq import AsyncGroq

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
groq_client = AsyncGroq(api_key=GROQ_API_KEY)

SCHEME = "https://"
API_HOST = "public-api.prozorro.gov.ua"

SYSTEM_PROMPT = """
Ти — тендерний експерт та юрист із публічних закупівель України (ЗУ «Про публічні закупівлі», Постанова КМУ № 1178).
У тебе є прямий доступ до інтернету та відкриття веб-сторінок у реальному часі.

ЗАВДАННЯ: Користувач скинув посилання на тендер (Prozorro, SmartTender, Zakupivli.Pro тощо), номер тендера або текст документації.
1. Обов'язково перейди за посиланням / знайди цей тендер у мережі та прочитай його актуальні дані (предмет закупівлі, бюджет, замовника, строки, вимоги ТД).
2. Видай МАКСИМАЛЬНО КОРОТКУ, чітку шпаргалку без води (до 1800 символів), мовою запиту користувача:

1. 📦 Суть та гроші: Що купують, кількість, бюджет (з ПДВ/без), дедлайн подання та строк поставки.
2. 💰 Ціна та вигода (+-): Орієнтовна ринкова ціна цього товару в Україні × кількість. Короткий вердикт: вигідно чи бюджет занижений.
3. 📄 Що по документах (Постанова №1178): Які довідки, сертифікати, аналогічні договори чи забезпечення потрібні.
4. ⚠️ Підводні камені: Умови оплати (відстрочка/післяплата), штрафи або вимоги під «свого» постачальника.
5. 🚀 Що робити далі (1-2-3): 3 конкретні кроки прямо зараз.
"""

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

def get_tender_full_info(tender_id_or_url: str) -> str:
    return (
        f"Відкрий у реальному часі та детально проаналізуй цей тендер за посиланням/номером: {tender_id_or_url}\n"
        f"Знайди на сторінці точну назву товару, кількість, очікувану вартість, замовника, кінцевий строк подання пропозицій та вимоги тендерної документації."
    )

async def ask_ai(prompt: str) -> str:
    last_err = ""
    for model in ("groq/compound", "groq/compound-mini", "openai/gpt-oss-120b"):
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
