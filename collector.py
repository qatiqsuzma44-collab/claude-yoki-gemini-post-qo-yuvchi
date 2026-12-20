"""
O'zbek kimyo kanallari uchun 4 bosqichli avtomatik yig'uvchi va filtr (Telethon + Gemini API).
GitHub Actions'da jadval bo'yicha ishlashga moslashtirilgan.
"""

import asyncio
import hashlib
import json
import logging
import os
import re
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

import requests
from google import genai
from google.genai import types
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.types import DocumentAttributeFilename, Message

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("kimyo_collector")

# ---------------------------------------------------------------------------
# 1. Konfiguratsiya va 6 ta donor kanal
# ---------------------------------------------------------------------------
DONOR_CHANNELS = [
    "KimyoMilliySertifikat",
    "kimyo",
    "Attestatsiyakimyo_01",
    "icc_kimyo",
    "KimyoKitoblariOlami",
    "kimyoBM",
]

ALLOWED_DOC_EXTENSIONS = (".pdf", ".docx", ".pptx", ".xlsx")
STATE_FILE = Path("state.json")
INITIAL_FETCH_LIMIT = int(os.getenv("INITIAL_FETCH_LIMIT", "5"))
MAX_FETCH_PER_RUN = int(os.getenv("MAX_FETCH_PER_RUN", "25"))
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
BOT_API_MAX_BYTES = 48 * 1024 * 1024  # 48 MB (Bot API limiti 50 MB)

# 1-bosqich: Qattiq blok (darhol rad etiladigan iboralar)
HARD_BLOCK_KEYWORDS = [
    # Sotuv va qabul
    "kursga qabul",
    "ro'yxatdan o'ting",
    "ro‘yxatdan o‘ting",
    "chegirma",
    "aksiya",
    "to'lov",
    "to‘lov",
    "karta raqam",
    "narxi",
    "so'm",
    "so‘m",
    "buyurtma berish",
    "hamkorlik",
    "reklama bo'yicha",
    "reklama bo‘yicha",
    "admin:",
    # Vebinar va efir chorlovlari
    "vebinar boshlandi",
    "jonli efir",
    "youtube orqali ulaning",
    "bepul yutib oling",
    "qo'shilish sharti",
    "qo‘shilish sharti",
    "yopiq kanalda bo'ladi",
    "yopiq kanalda bo‘ladi",
]

# Oxirgi qatorlardagi kanal imzosini aniqlovchi andozalar
SIGNATURE_LINE_PATTERNS = [
    re.compile(r"(kanalimiz|guruhimiz|bizga qo['‘’]?shiling|obuna bo['‘’]?ling|do['‘’]?stlaringizga ulashing|ulashish|manba)\s*:", re.IGNORECASE),
    re.compile(r"https?://t\.me/\S+", re.IGNORECASE),
    re.compile(r"\bt\.me/\S+", re.IGNORECASE),
    re.compile(r"^\s*@[a-zA-Z0-9_]{4,}\s*$"),
    re.compile(r"@[a-zA-Z0-9_]{4,}\s*[|•—\-]\s*@[a-zA-Z0-9_]{4,}"),
]

CATEGORY_DEFAULT_TAG = {
    "TEST_MASALA": "#DTM",
    "NAZARIYA_SHPARGALKA": "#Nazariya",
    "OLIMPIADA": "#Olimpiada",
    "KITOB_DARSLIK": "#Kitob_PDF",
    "VIDEO_TAHLIL": "#Video_Tahlil",
}

GEMINI_SYSTEM_PROMPT = """Sen o'zbek tilidagi kimyo ta'limi bo'yicha qat'iy kontent-filtr va muharrirsan.
Senga Telegramdagi kimyo kanallaridan olingan post (matn, fayl nomi va/yoki rasm) beriladi.

Vazifang: postni tahlil qilib, FAQAT quyidagi JSON formatida javob qaytarish.

QABUL QILINADIGAN TOIFALAR (keep: true):
- TEST_MASALA — DTM (BMBA), Milliy sertifikat, attestatsiya yoki mavzuli kimyo savollari/yechimlari.
- NAZARIYA_SHPARGALKA — formulalar, reaksiya jadvallari, qoidalar, mnemonika.
- OLIMPIADA — maktab, tuman, viloyat va respublika bosqichi kimyo masalalari.
- KITOB_DARSLIK — kimyodan darsliklar, qo'llanmalar, test to'plamlari (PDF/DOCX/PPTX/XLSX).
- VIDEO_TAHLIL — aniq bir kimyo mavzusi yoki masalasining yechimi tushuntirilgan video/havola.

RAD ETILADIGAN TOIFALAR (keep: false):
- YASHIRIN_REKLAMA — "101 kishi 100% oldi", "o'quvchimiz natijasi", "bepul marafon", "kitob sovg'a qilamiz", o'quv markazi maqtovi.
- KURS_ELONI — yangi guruh ochilishi, vebinar e'loni, obuna so'rash, ustozga yozilish.
- SHAXSIY_VA_TABRIK — bayram tabriklari, motivatsion iqtiboslar, kanal adminining shaxsiy xabarlari.
- BOSHQA_FAN — kimyoga aloqasiz (masalan, faqat biologiya, matematika yoki majburiy fanlar) postlar.

RASM SIYOSATI (image_action):
- Agar rasm bo'lmasa -> "TEXT_ONLY"
- Agar rasmda oddiy matnli masala yoki ABCD test bo'lsa -> "TEXT_ONLY" va rasmdagi barcha matnni clean_text ga to'liq, xatosiz ko'chirib yoz (begona logotipli rasm tashlab yuboriladi).
- Agar rasmda organik tuzilish formulasi, reaksiya zanjiri, grafik yoki jadval bo'lsa va begona kanal logotipi/watermarki BO'LMASA -> "KEEP_IMAGE".
- Agar rasmda organik formula/grafik/jadval bor, LEKIN ustida begona kanal nomi, @username yoki watermark BO'LSA -> "MANUAL_CHECK" va has_watermark: true.

MATNNI TOZALASH (clean_text):
- Begona kanal nomi, @username, t.me havolalari va reklama qatorlarini butunlay olib tashla.
- Kimyoviy formulalarni Unicode indekslar bilan chiroyli tartibla (masalan: H₂SO₄, Fe³⁺, SO₄²⁻, →, ⇌).
- Asl ilmiy mazmun, sonlar va javob variantlarini (A, B, C, D) o'zgartirma.

AUDITORIYA TEGLARI (audience_tags):
Mos keladigan 1–3 ta teg tanla, masalan:
#7_8_sinf, #9_11_sinf, #MilliySertifikat, #DTM, #Olimpiada, #Attestatsiya, #Ustoz_Talaba, #Kitob_PDF.

Qaytariladigan JSON strukturasi:
{
  "keep": true,
  "category": "TEST_MASALA",
  "audience_tags": ["#9_11_sinf", "#MilliySertifikat"],
  "topic": "Qisqa mavzu nomi",
  "image_action": "TEXT_ONLY",
  "has_watermark": false,
  "clean_text": "Tozalangan va tartiblangan matn"
}
"""


# ---------------------------------------------------------------------------
# 2. Holat (state.json) boshqaruvi
# ---------------------------------------------------------------------------
def load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"last_ids": {}, "seen_text_hashes": [], "seen_file_sigs": []}


def save_state(state: dict[str, Any]) -> None:
    state["seen_text_hashes"] = state["seen_text_hashes"][-5000:]
    state["seen_file_sigs"] = state["seen_file_sigs"][-5000:]
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# 3. 1-bosqich: Aqlli kesish va qattiq blok
# ---------------------------------------------------------------------------
def strip_channel_signature(text: str) -> str:
    """Oxirgi 1-4 qatordagi kanal imzolari va havolalarni qirqib tashlaydi."""
    if not text:
        return ""
    lines = text.strip().splitlines()
    trimmed = 0
    while lines and trimmed < 4:
        last_line = lines[-1].strip()
        if not last_line:
            lines.pop()
            continue
        if any(pat.search(last_line) for pat in SIGNATURE_LINE_PATTERNS):
            lines.pop()
            trimmed += 1
        else:
            break
    return "\n".join(lines).strip()


def has_hard_block(text: str) -> bool:
    low = text.lower()
    return any(kw in low for kw in HARD_BLOCK_KEYWORDS)


def get_document_info(msg: Message) -> tuple[str, int] | None:
    """Agar ruxsat etilgan hujjat (.pdf/.docx/.pptx/.xlsx) bo'lsa (nomi, hajmi) qaytaradi."""
    if not msg.document:
        return None
    filename = ""
    for attr in msg.document.attributes:
        if isinstance(attr, DocumentAttributeFilename):
            filename = attr.file_name or ""
            break
    if not filename.lower().endswith(ALLOWED_DOC_EXTENSIONS):
        return None
    return filename, int(msg.document.size or 0)


# ---------------------------------------------------------------------------
# 4. 2-bosqich: Ikki tomonlama dublikat filtri
# ---------------------------------------------------------------------------
def compute_text_hash(text: str) -> str:
    cleaned = re.sub(r"@[a-zA-Z0-9_]+", "", text)
    cleaned = re.sub(r"https?://\S+|t\.me/\S+", "", cleaned)
    # Faqat harf va raqamlarni qoldirish (emoji, tinish belgilari va probellarsiz)
    cleaned = re.sub(r"[^\w]", "", cleaned, flags=re.UNICODE).lower()
    if len(cleaned) < 20:
        return ""
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


def compute_file_signature(filename: str, size_bytes: int) -> str:
    norm_name = re.sub(r"[^\w]", "", filename, flags=re.UNICODE).lower()
    return f"{norm_name}:{size_bytes}"


# ---------------------------------------------------------------------------
# 5. 3-bosqich: Gemini API multimodal JSON filtri
# ---------------------------------------------------------------------------
def analyze_with_gemini(
    client: genai.Client,
    text: str,
    filenames: list[str],
    photo_bytes_list: list[bytes],
    source_channel: str,
) -> dict[str, Any] | None:
    parts: list[Any] = []
    meta_lines = [f"Manba kanal: @{source_channel}"]
    if filenames:
        meta_lines.append("Biriktirilgan fayllar: " + ", ".join(filenames))
    meta_lines.append("Post matni:\n" + (text if text else "(Matnsiz, faqat media/fayl)"))
    parts.append("\n".join(meta_lines))

    for img_bytes in photo_bytes_list[:3]:
        parts.append(types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"))

    try:
        resp = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=parts,
            config=types.GenerateContentConfig(
                system_instruction=GEMINI_SYSTEM_PROMPT,
                response_mime_type="application/json",
                temperature=0.1,
            ),
        )
        raw = (resp.text or "").strip()
        return json.loads(raw)
    except Exception as exc:
        log.error("Gemini tahlil xatosi (@%s): %s", source_channel, exc)
        return None


# ---------------------------------------------------------------------------
# 6. 4-bosqich: Pasport formatlash va yopiq kanalga yuborish
# ---------------------------------------------------------------------------
def format_passport(result: dict[str, Any], source_channel: str) -> str:
    tags: list[str] = []
    category = result.get("category", "")
    default_tag = CATEGORY_DEFAULT_TAG.get(category)
    if default_tag:
        tags.append(default_tag)
    for t in result.get("audience_tags") or []:
        t_clean = t if t.startswith("#") else f"#{t}"
        if t_clean not in tags:
            tags.append(t_clean)
    if result.get("image_action") == "MANUAL_CHECK" or result.get("has_watermark"):
        if result.get("image_action") == "MANUAL_CHECK" and "#watermark_bor" not in tags:
            tags.append("#watermark_bor")

    header = " ".join(tags) if tags else "#Kimyo"
    topic = (result.get("topic") or "").strip()
    clean_text = (result.get("clean_text") or "").strip()

    blocks = [header]
    if topic:
        blocks.append(f"📌 Mavzu: {topic}")
    if clean_text:
        blocks.append(clean_text)
    blocks.append(f"Manba: @{source_channel}")
    return "\n\n".join(blocks)


def send_via_bot_api(bot_token: str, chat_id: str, text: str) -> bool:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    resp = requests.post(
        url,
        json={"chat_id": chat_id, "text": text[:4096], "disable_web_page_preview": True},
        timeout=30,
    )
    if not resp.ok:
        log.warning("Bot API sendMessage xatosi: %s", resp.text)
    return resp.ok


async def publish_post(
    tg_client: TelegramClient,
    bot_token: str | None,
    target_channel: int | str,
    passport_text: str,
    image_action: str,
    photo_msgs: list[Message],
    doc_msgs: list[tuple[Message, str, int]],
) -> None:
    """Yaroqli postni 4-bosqich qoidalariga ko'ra yopiq kanalga yuboradi."""
    with tempfile.TemporaryDirectory() as tmpdir:
        # 1) Hujjat fayllari (.pdf, .docx, .pptx, .xlsx)
        if doc_msgs:
            first = True
            for msg, fname, _size in doc_msgs:
                local_path = os.path.join(tmpdir, fname)
                await tg_client.download_media(msg, file=local_path)
                caption = passport_text if first else f"📎 {fname}"
                first = False
                if len(caption) <= 1024:
                    await tg_client.send_file(target_channel, local_path, caption=caption)
                else:
                    await tg_client.send_file(target_channel, local_path, caption=caption[:1020] + "...")
                    await tg_client.send_message(target_channel, caption)
            return

        # 2) Rasmlar (KEEP_IMAGE yoki MANUAL_CHECK)
        if photo_msgs and image_action in ("KEEP_IMAGE", "MANUAL_CHECK"):
            saved_paths: list[str] = []
            for idx, pmsg in enumerate(photo_msgs):
                p_path = os.path.join(tmpdir, f"img_{idx}.jpg")
                downloaded = await tg_client.download_media(pmsg, file=p_path)
                if downloaded:
                    saved_paths.append(downloaded)
            if saved_paths:
                if len(passport_text) <= 1024:
                    await tg_client.send_file(target_channel, saved_paths, caption=passport_text)
                else:
                    short_cap = passport_text.splitlines()[0]
                    await tg_client.send_file(target_channel, saved_paths, caption=short_cap)
                    await tg_client.send_message(target_channel, passport_text)
                return

        # 3) Faqat matn (TEXT_ONLY yoki rasmsiz post)
        if bot_token:
            ok = send_via_bot_api(bot_token, str(target_channel), passport_text)
            if ok:
                return
        await tg_client.send_message(target_channel, passport_text, link_preview=False)


# ---------------------------------------------------------------------------
# 7. Albomlarni (grouped_id) birlashtirish va asosiy sikl
# ---------------------------------------------------------------------------
def group_messages(messages: list[Message]) -> list[list[Message]]:
    """Ketma-ket xabarlarni grouped_id bo'yicha bitta albomga birlashtiradi."""
    ordered = sorted(messages, key=lambda m: m.id)
    groups: list[list[Message]] = []
    by_gid: dict[int, list[Message]] = {}

    for msg in ordered:
        if msg.grouped_id:
            if msg.grouped_id not in by_gid:
                bucket: list[Message] = []
                by_gid[msg.grouped_id] = bucket
                groups.append(bucket)
            by_gid[msg.grouped_id].append(msg)
        else:
            groups.append([msg])
    return groups


async def process_channel(
    tg_client: TelegramClient,
    gemini_client: genai.Client,
    bot_token: str | None,
    target_channel: int | str,
    channel_username: str,
    state: dict[str, Any],
) -> int:
    last_id = int(state["last_ids"].get(channel_username, 0))
    if last_id == 0:
        raw_msgs = await tg_client.get_messages(channel_username, limit=INITIAL_FETCH_LIMIT)
    else:
        raw_msgs = await tg_client.get_messages(
            channel_username, min_id=last_id, limit=MAX_FETCH_PER_RUN
        )

    messages = [m for m in raw_msgs if isinstance(m, Message)]
    if not messages:
        log.info("@%s: yangi post yo'q.", channel_username)
        return 0

    max_seen_id = max(m.id for m in messages)
    post_groups = group_messages(messages)
    published_count = 0

    for group in post_groups:
        raw_text = "\n".join(m.message for m in group if m.message).strip()
        cleaned_text = strip_channel_signature(raw_text)

        doc_msgs: list[tuple[Message, str, int]] = []
        photo_msgs: list[Message] = []
        for m in group:
            doc_info = get_document_info(m)
            if doc_info:
                doc_msgs.append((m, doc_info[0], doc_info[1]))
            elif m.photo:
                photo_msgs.append(m)

        has_allowed_doc = len(doc_msgs) > 0
        has_media = has_allowed_doc or len(photo_msgs) > 0 or any(m.video for m in group)

        # 1-bosqich: Qattiq blok
        if cleaned_text and has_hard_block(cleaned_text):
            log.info("@%s #%s: qattiq blok bilan rad etildi.", channel_username, group[0].id)
            continue

        # 1-bosqich: Uzunlik filtri (fayl istisnosi bilan)
        if not has_media and len(cleaned_text) < 40:
            log.info("@%s #%s: juda qisqa matn (<40 belgi), o'tkazib yuborildi.", channel_username, group[0].id)
            continue
        if not cleaned_text and not has_media:
            continue

        # 2-bosqich: Dublikat filtri (Matn izi + Fayl izi)
        text_hash = compute_text_hash(cleaned_text) if cleaned_text else ""
        if text_hash and text_hash in state["seen_text_hashes"]:
            log.info("@%s #%s: matn dublikati, o'tkazib yuborildi.", channel_username, group[0].id)
            continue

        new_doc_msgs: list[tuple[Message, str, int]] = []
        new_file_sigs: list[str] = []
        for m, fname, fsize in doc_msgs:
            sig = compute_file_signature(fname, fsize)
            if sig in state["seen_file_sigs"]:
                log.info("@%s #%s: fayl dublikati (%s), o'tkazib yuborildi.", channel_username, m.id, fname)
            else:
                new_doc_msgs.append((m, fname, fsize))
                new_file_sigs.append(sig)

        if doc_msgs and not new_doc_msgs:
            continue

        # 3-bosqich: Gemini API multimodal filtri
        photo_bytes_list: list[bytes] = []
        for pmsg in photo_msgs[:3]:
            b = await tg_client.download_media(pmsg, file=bytes)
            if isinstance(b, bytes):
                photo_bytes_list.append(b)

        filenames = [fname for _, fname, _ in new_doc_msgs]
        ai_result = analyze_with_gemini(
            gemini_client, cleaned_text, filenames, photo_bytes_list, channel_username
        )
        if not ai_result:
            continue

        if not ai_result.get("keep"):
            log.info(
                "@%s #%s: Gemini rad etdi (%s).",
                channel_username,
                group[0].id,
                ai_result.get("category"),
            )
            continue

        # 4-bosqich: Pasport formatlash va yopiq kanalga yuborish
        passport_text = format_passport(ai_result, channel_username)
        image_action = ai_result.get("image_action", "TEXT_ONLY")

        await publish_post(
            tg_client=tg_client,
            bot_token=bot_token,
            target_channel=target_channel,
            passport_text=passport_text,
            image_action=image_action,
            photo_msgs=photo_msgs,
            doc_msgs=new_doc_msgs,
        )

        if text_hash:
            state["seen_text_hashes"].append(text_hash)
        state["seen_file_sigs"].extend(new_file_sigs)
        published_count += 1
        log.info("@%s #%s: yopiq kanalga joylandi (%s).", channel_username, group[0].id, ai_result.get("category"))
        await asyncio.sleep(2)

    state["last_ids"][channel_username] = max_seen_id
    return published_count


async def main() -> None:
    api_id = int(os.environ["TG_API_ID"])
    api_hash = os.environ["TG_API_HASH"]
    tg_session = os.environ["TG_SESSION"]
    gemini_key = os.environ["GEMINI_API_KEY"]
    target_raw = os.environ["TARGET_CHANNEL_ID"].strip()
    bot_token = os.getenv("BOT_TOKEN", "").strip() or None

    target_channel: int | str = int(target_raw) if target_raw.lstrip("-").isdigit() else target_raw

    gemini_client = genai.Client(api_key=gemini_key)
    state = load_state()

    async with TelegramClient(StringSession(tg_session), api_id, api_hash) as tg_client:
        total = 0
        for ch in DONOR_CHANNELS:
            try:
                total += await process_channel(
                    tg_client, gemini_client, bot_token, target_channel, ch, state
                )
            except Exception as exc:
                log.error("@%s kanalini o'qishda xato: %s", ch, exc)
        save_state(state)
        log.info("Yakunlandi. Jami yopiq kanalga joylangan postlar: %d", total)


if __name__ == "__main__":
    asyncio.run(main())
