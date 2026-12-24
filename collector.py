"""
O'zbek kimyo kanallari uchun sodda avtomatik yig'uvchi (t.me/s veb-sahifa + Gemini API + Telegram bot).

Ishlash tartibi:
  1) Har bir ochiq kanalning hammaga ochiq veb-sahifasidan (https://t.me/s/<kanal>) yangi postlar o'qiladi.
  2) Qattiq blok so'zlari va dublikatlar chiqarib tashlanadi.
  3) Gemini post kimyoga oid foydali material ekanini tekshiradi va matnni tozalaydi.
  4) Bot yaroqli postni yopiq kanalingizga "pasport" ko'rinishida yuboradi.

Kerakli GitHub Secrets: GEMINI_API_KEY, BOT_TOKEN, TARGET_CHANNEL_ID.
"""

import hashlib
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup, Tag
from google import genai
from google.genai import types

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("kimyo_collector")

# ---------------------------------------------------------------------------
# 1. Sozlamalar
# ---------------------------------------------------------------------------
DONOR_CHANNELS = [
    "KimyoMilliySertifikat",
    "kimyo",
    "Attestatsiyakimyo_01",
    "icc_kimyo",
    "KimyoKitoblariOlami",
    "kimyoBM",
    "AzizbekMaripov_Kimyo",
    "Kimyo_Yangiliklari",
]

STATE_FILE = Path("state.json")
INITIAL_FETCH_LIMIT = int(os.getenv("INITIAL_FETCH_LIMIT", "5"))  # birinchi ishga tushishda har kanaldan nechta post
MAX_PAGES = int(os.getenv("MAX_PAGES", "3"))  # bitta kanaldan bir martada o'qiladigan sahifalar (har birida ~20 post)
# Flash-Lite: bepul tarifda kuniga ~500 so'rov (oddiy Flash atigi ~20 ta beradi)
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "").strip() or "gemini-3.5-flash-lite"
GEMINI_PAUSE_SEC = float(os.getenv("GEMINI_PAUSE_SEC", "13"))  # bepul tarif: daqiqasiga 5 ta so'rovdan oshmaslik uchun
VIDEO_MAX_BYTES = 45 * 1024 * 1024  # bot orqali yuboriladigan video chegarasi (Bot API limiti 50 MB)
PHOTO_MAX_BYTES = 9 * 1024 * 1024
DRY_RUN = os.getenv("DRY_RUN", "").strip() == "1"  # 1 bo'lsa, kanalga yubormaydi, faqat logga yozadi

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "uz,ru;q=0.8,en;q=0.6",
}

# 1-bosqich: Qattiq blok (darhol rad etiladigan iboralar)
HARD_BLOCK_KEYWORDS = [
    "kursga qabul", "ro'yxatdan o'ting", "ro‘yxatdan o‘ting", "chegirma", "aksiya",
    "to'lov", "to‘lov", "karta raqam", "narxi", "so'm", "so‘m", "buyurtma berish",
    "hamkorlik", "reklama bo'yicha", "reklama bo‘yicha", "admin:",
    "vebinar boshlandi", "jonli efir", "youtube orqali ulaning", "bepul yutib oling",
    "qo'shilish sharti", "qo‘shilish sharti", "yopiq kanalda bo'ladi", "yopiq kanalda bo‘ladi",
]

# Oxirgi qatorlardagi kanal imzosini aniqlovchi andozalar
SIGNATURE_LINE_PATTERNS = [
    re.compile(r"(kanalimiz|guruhimiz|bizga qo['‘’]?shiling|obuna bo['‘’]?ling|do['‘’]?stlaringizga ulashing|ulashish|manba)\s*:", re.IGNORECASE),
    re.compile(r"https?://t\.me/\S+", re.IGNORECASE),
    re.compile(r"\bt\.me/\S+", re.IGNORECASE),
    re.compile(r"^\s*@[a-zA-Z0-9_]{4,}\s*$"),
    re.compile(r"@[a-zA-Z0-9_]{4,}\s*[|•—\-]\s*@[a-zA-Z0-9_]{4,}"),
]

# Yuklab bo'lmaydigan onlayn testlar: bot, Google Forms va test saytlari havolalari
TEST_LINK_RE = re.compile(
    r"^(?:https?://)?(?:"
    r"(?:t|telegram)\.me/[a-z0-9_]*bot(?:[/?].*)?$"
    r"|forms\.gle/|docs\.google\.com/forms/"
    r"|(?:[\w-]+\.)*(?:quizizz|wayground|kahoot|onlinetestpad|testmoz|quizlet|wordwall|netlify|vercel)\.[a-z]+(?:/|$)"
    r")",
    re.IGNORECASE,
)
# Boshqa kanaldagi postga havola (masalan, yuklab olish yopilgan kanaldagi test fayli)
POST_LINK_RE = re.compile(r"^(?:https?://)?t\.me/([a-z0-9_]+)/\d+(?:\?.*)?$", re.IGNORECASE)
TEST_WORD_RE = re.compile(r"\b(?:test|viktorina|quiz|imtihon|mock|yozma ish|variant)", re.IGNORECASE)
# Test o'zi emas, uning natijasi yoki tugagani haqidagi postlar
TEST_RESULT_RE = re.compile(
    r"natija|reyting|yakunlandi|tugadi|eng qiyin savol|g['‘’ʻʼ]?olib", re.IGNORECASE
)

CATEGORY_DEFAULT_TAG = {
    "ONLAYN_TEST": "#Onlayn_test",
    "TEST_MASALA": "#DTM",
    "NAZARIYA_SHPARGALKA": "#Nazariya",
    "OLIMPIADA": "#Olimpiada",
    "KITOB_DARSLIK": "#Kitob_PDF",
    "VIDEO_TAHLIL": "#Video_Tahlil",
}

GEMINI_SYSTEM_PROMPT = """Sen o'zbek tilidagi kimyo ta'limi bo'yicha qat'iy kontent-filtr va muharrirsan.
Senga Telegramdagi kimyo kanallaridan olingan post (matn, fayl nomi, video, so'rovnoma va/yoki rasm) beriladi.

Vazifang: postni tahlil qilib, FAQAT quyidagi JSON formatida javob qaytarish.

QABUL QILINADIGAN TOIFALAR (keep: true):
- TEST_MASALA — DTM (BMBA), Milliy sertifikat, attestatsiya yoki mavzuli kimyo savollari/yechimlari, kimyo viktorinalari.
- NAZARIYA_SHPARGALKA — formulalar, reaksiya jadvallari, qoidalar, mnemonika.
- OLIMPIADA — maktab, tuman, viloyat va respublika bosqichi kimyo masalalari.
- KITOB_DARSLIK — kimyodan darsliklar, qo'llanmalar, test to'plamlari (PDF/DOCX/PPTX/XLSX).
- ONLAYN_TEST — bot, Google Forms sayt yoki boshqa kanaldagi post orqali beriladigan kimyo testi, varianti yoki yozma ishi, shu jumladan ularning yechimlari (post matnida "ONLAYN TEST HAVOLASI" ko'rsatiladi). "Test boshlandi" degan e'lon bo'lsa ham QABUL QILINADI. Faqat boshqa fan testi, pullik test yoki test natijalari bo'lsa rad et. clean_text ga test nomi, sanasi, savollar soni va vaqtini yoz.
- VIDEO_TAHLIL — aniq bir kimyo mavzusi yoki masalasining yechimi tushuntirilgan video yoki havola.

RAD ETILADIGAN TOIFALAR (keep: false):
- YASHIRIN_REKLAMA — "101 kishi 100% oldi", "o'quvchimiz natijasi", "bepul marafon", "kitob sovg'a qilamiz", o'quv markazi maqtovi.
- KURS_ELONI — yangi guruh ochilishi, vebinar e'loni, obuna so'rash, ustozga yozilish.
- SHAXSIY_VA_TABRIK — bayram tabriklari, motivatsion iqtiboslar, kanal adminining shaxsiy xabarlari.
- BOSHQA_FAN — kimyoga aloqasiz postlar.

RASM SIYOSATI (image_action):
- Agar rasm bo'lmasa -> "TEXT_ONLY".
- Agar rasmda oddiy matnli masala yoki ABCD test bo'lsa -> "TEXT_ONLY" va rasmdagi barcha matnni clean_text ga to'liq, xatosiz ko'chirib yoz.
- Agar rasmda organik tuzilish formulasi, reaksiya zanjiri, grafik yoki jadval bo'lsa va begona kanal logotipi/watermarki BO'LMASA -> "KEEP_IMAGE".
- Agar rasmda formula/grafik/jadval bor, LEKIN ustida begona kanal nomi, @username yoki watermark BO'LSA -> "MANUAL_CHECK" va has_watermark: true.

MATNNI TOZALASH (clean_text):
- Begona kanal nomi, @username, t.me havolalari va reklama qatorlarini butunlay olib tashla.
- YouTube va boshqa foydali (t.me bo'lmagan) havolalarni saqlab qol.
- Kimyoviy formulalarni Unicode indekslar bilan chiroyli tartibla (masalan: H₂SO₄, Fe³⁺, SO₄²⁻, →, ⇌).
- Asl ilmiy mazmun, sonlar va javob variantlarini (A, B, C, D) o'zgartirma.

AUDITORIYA TEGLARI (audience_tags): 1–3 ta teg tanla, masalan:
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
# 2. Holat (state.json)
# ---------------------------------------------------------------------------
def load_state() -> dict[str, Any]:
    state = {"last_ids": {}, "seen_text_hashes": [], "seen_file_sigs": []}
    if STATE_FILE.exists():
        try:
            state.update(json.loads(STATE_FILE.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            log.warning("state.json buzilgan, yangidan boshlanadi.")
    return state


def save_state(state: dict[str, Any]) -> None:
    state["seen_text_hashes"] = state["seen_text_hashes"][-5000:]
    state["seen_file_sigs"] = state["seen_file_sigs"][-5000:]
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# 3. t.me/s veb-sahifasidan postlarni o'qish
# ---------------------------------------------------------------------------
BG_URL_RE = re.compile(r"background-image:\s*url\(['\"]?(.*?)['\"]?\)")


def _bg_url(tag: Tag | None) -> str:
    if not tag:
        return ""
    m = BG_URL_RE.search(tag.get("style", ""))
    return m.group(1) if m else ""


def collect_test_links(block: Tag, channel: str) -> list[str]:
    """Postdagi (matn va tugmalardagi) onlayn test havolalarini takrorsiz qaytaradi."""
    links: list[str] = []
    for a in block.select(".tgme_widget_message_text a[href], a.tgme_widget_message_inline_button[href]"):
        if a.find_parent(class_="tgme_widget_message_reply"):
            continue
        href = a["href"].strip()
        post_link = POST_LINK_RE.search(href)
        other_channel = bool(post_link and post_link.group(1).lower() != channel.lower())
        if (TEST_LINK_RE.search(href) or other_channel) and href not in links:
            links.append(href)
    return links


def _html_text(node: Tag) -> str:
    """Post matnini qatorlar va foydali havolalar bilan oddiy matnga aylantiradi."""
    for br in node.find_all("br"):
        br.replace_with("\n")
    for a in node.find_all("a"):
        href = a.get("href", "")
        label = a.get_text()
        # Hashteglar (?q=...) va t.me havolalari (@mention) matn ko'rinishida qoladi
        if not href.startswith("http") or "t.me/" in href:
            continue
        if label.strip() == href or label.strip().rstrip("…") in href:
            a.replace_with(href)  # qisqartirilgan havola o'rniga to'liq manzil
        else:
            a.replace_with(f"{label} ({href})")
    return node.get_text().strip()


def parse_post(block: Tag, channel: str) -> dict[str, Any] | None:
    data_post = block.get("data-post", "")
    if "/" not in data_post:
        return None
    try:
        post_id = int(data_post.split("/")[-1])
    except ValueError:
        return None

    test_links = collect_test_links(block, channel)  # _html_text havolalarni o'zgartirishidan oldin

    # Asosiy matn (javob qilingan xabardagi iqtibos matni emas)
    text = ""
    for node in block.select(".tgme_widget_message_text"):
        if node.find_parent(class_="tgme_widget_message_reply"):
            continue
        text = _html_text(node)
        break

    photos = [
        _bg_url(a)
        for a in block.select("a.tgme_widget_message_photo_wrap")
        if _bg_url(a)
    ]

    videos: list[dict[str, str]] = []
    for player in block.select(".tgme_widget_message_video_player"):
        video_tag = player.select_one("video")
        videos.append({
            "url": video_tag.get("src", "") if video_tag else "",
            "thumb": _bg_url(player.select_one(".tgme_widget_message_video_thumb")),
        })
    too_big_media = bool(block.select_one(".message_media_not_supported"))

    documents = []
    for doc in block.select(".tgme_widget_message_document"):
        title = doc.select_one(".tgme_widget_message_document_title")
        extra = doc.select_one(".tgme_widget_message_document_extra")
        documents.append({
            "name": title.get_text(strip=True) if title else "fayl",
            "size": extra.get_text(strip=True) if extra else "",
        })
    has_audio = bool(block.select_one(".tgme_widget_message_voice_player, .tgme_widget_message_audio_player"))

    poll = None
    poll_node = block.select_one(".tgme_widget_message_poll")
    if poll_node:
        q = poll_node.select_one(".tgme_widget_message_poll_question")
        options = [o.get_text(strip=True) for o in poll_node.select(".tgme_widget_message_poll_option_text")]
        poll = {"question": q.get_text(strip=True) if q else "", "options": options}

    return {
        "id": post_id,
        "channel": channel,
        "link": f"https://t.me/{channel}/{post_id}",
        "text": text,
        "photos": photos,
        "videos": videos,
        "too_big_media": too_big_media,
        "documents": documents,
        "has_audio": has_audio,
        "poll": poll,
        "test_links": test_links,
    }


def is_online_test(post: dict[str, Any]) -> bool:
    text = post["text"]
    return bool(post["test_links"] and TEST_WORD_RE.search(text) and not TEST_RESULT_RE.search(text))


def fetch_page(channel: str, before: int | None = None) -> list[dict[str, Any]]:
    url = f"https://t.me/s/{channel}"
    params = {"before": before} if before else None
    resp = requests.get(url, params=params, headers=HTTP_HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    posts = []
    for block in soup.select("div.tgme_widget_message[data-post]"):
        post = parse_post(block, channel)
        if post:
            posts.append(post)
    return posts


def fetch_new_posts(channel: str, last_id: int) -> list[dict[str, Any]]:
    """last_id dan keyingi postlarni (eskidan yangiga tartibda) qaytaradi."""
    collected: dict[int, dict[str, Any]] = {}
    before = None
    for _ in range(MAX_PAGES):
        page = fetch_page(channel, before)
        if not page:
            break
        for p in page:
            collected[p["id"]] = p
        oldest = min(p["id"] for p in page)
        if last_id == 0 or oldest <= last_id:
            break
        before = oldest
        time.sleep(1)

    posts = sorted(collected.values(), key=lambda p: p["id"])
    if last_id == 0:
        return posts[-INITIAL_FETCH_LIMIT:]
    return [p for p in posts if p["id"] > last_id]


def download(url: str, max_bytes: int) -> bytes | None:
    """Faylni yuklab oladi; chegaradan katta bo'lsa None qaytaradi."""
    if not url:
        return None
    try:
        with requests.get(url, headers=HTTP_HEADERS, timeout=60, stream=True) as resp:
            resp.raise_for_status()
            size = int(resp.headers.get("Content-Length") or 0)
            if size > max_bytes:
                return None
            chunks, total = [], 0
            for chunk in resp.iter_content(64 * 1024):
                total += len(chunk)
                if total > max_bytes:
                    return None
                chunks.append(chunk)
            return b"".join(chunks)
    except requests.RequestException as exc:
        log.warning("Yuklab bo'lmadi (%s): %s", url[:80], exc)
        return None


# ---------------------------------------------------------------------------
# 4. 1–2-bosqich: imzoni kesish, qattiq blok, dublikatlar
# ---------------------------------------------------------------------------
def strip_channel_signature(text: str) -> str:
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


HARD_BLOCK_RE = re.compile(
    "|".join(r"(?<!\w)" + re.escape(kw) for kw in HARD_BLOCK_KEYWORDS), re.IGNORECASE
)


def has_hard_block(text: str) -> bool:
    # So'z boshidan qidiriladi: "aksiya" topiladi, lekin "reaksiya" ichidagisi emas
    return bool(HARD_BLOCK_RE.search(text))


def compute_text_hash(text: str) -> str:
    cleaned = re.sub(r"@[a-zA-Z0-9_]+", "", text)
    cleaned = re.sub(r"https?://\S+|t\.me/\S+", "", cleaned)
    cleaned = re.sub(r"[^\w]", "", cleaned, flags=re.UNICODE).lower()
    if len(cleaned) < 20:
        return ""
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


def compute_file_signature(name: str, size: str) -> str:
    norm_name = re.sub(r"[^\w]", "", name, flags=re.UNICODE).lower()
    return f"{norm_name}:{size.replace(' ', '').lower()}"


# ---------------------------------------------------------------------------
# 5. 3-bosqich: Gemini filtri
# ---------------------------------------------------------------------------
def describe_post_for_gemini(post: dict[str, Any], text: str) -> str:
    lines = [f"Manba kanal: @{post['channel']}"]
    if post["documents"]:
        lines.append("Biriktirilgan fayllar: " + ", ".join(d["name"] for d in post["documents"]))
    if post["videos"] or post["too_big_media"]:
        lines.append("Postda video bor (rasm sifatida uning muqovasi berilgan bo'lishi mumkin).")
    if post["has_audio"]:
        lines.append("Postda audio bor.")
    if post["poll"]:
        lines.append("So'rovnoma/viktorina savoli: " + post["poll"]["question"])
        lines.append("Variantlar: " + " | ".join(post["poll"]["options"]))
    if is_online_test(post):
        lines.append("ONLAYN TEST HAVOLASI: " + ", ".join(post["test_links"]))
    lines.append("Post matni:\n" + (text or "(Matnsiz, faqat media/fayl)"))
    return "\n".join(lines)


def analyze_with_gemini(client: genai.Client, prompt_text: str, images: list[bytes]) -> dict[str, Any] | None:
    parts: list[Any] = [prompt_text]
    for img in images[:3]:
        parts.append(types.Part.from_bytes(data=img, mime_type="image/jpeg"))
    for attempt in range(3):
        try:
            resp = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=parts,
                config=types.GenerateContentConfig(
                    system_instruction=GEMINI_SYSTEM_PROMPT,
                    response_mime_type="application/json",
                ),
            )
            raw = (resp.text or "").strip()
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
            result = json.loads(raw)
            if isinstance(result, list):
                result = result[0] if result else {}
            return result if isinstance(result, dict) else None
        except Exception as exc:  # noqa: BLE001
            busy = any(s in str(exc) for s in ("503", "UNAVAILABLE", "overloaded"))
            if busy and attempt < 2:
                wait = 20 * (attempt + 1)
                log.warning("Gemini band (503), %s soniyadan keyin qayta uriniladi...", wait)
                time.sleep(wait)
                continue
            log.error("Gemini xatosi: %s", exc)
            return None
    return None


# ---------------------------------------------------------------------------
# 6. 4-bosqich: pasport va bot orqali yuborish
# ---------------------------------------------------------------------------
def format_passport(result: dict[str, Any], post: dict[str, Any]) -> str:
    tags: list[str] = []
    default_tag = CATEGORY_DEFAULT_TAG.get(result.get("category", ""))
    if default_tag:
        tags.append(default_tag)
    for t in result.get("audience_tags") or []:
        t_clean = t if str(t).startswith("#") else f"#{t}"
        if t_clean not in tags:
            tags.append(t_clean)
    if result.get("image_action") == "MANUAL_CHECK" and "#watermark_bor" not in tags:
        tags.append("#watermark_bor")

    blocks = [" ".join(tags) if tags else "#Kimyo"]
    topic = (result.get("topic") or "").strip()
    if topic:
        blocks.append(f"📌 Mavzu: {topic}")
    clean_text = (result.get("clean_text") or "").strip()
    if clean_text:
        blocks.append(clean_text)
    return "\n\n".join(blocks)


def attachment_notes(post: dict[str, Any], video_sent: bool) -> str:
    """Bot ko'chira olmaydigan narsalar uchun izoh va asl postga havola."""
    notes = []
    for d in post["documents"]:
        size = f" ({d['size']})" if d["size"] else ""
        notes.append(f"📎 Fayl: {d['name']}{size}")
    if (post["videos"] or post["too_big_media"]) and not video_sent:
        notes.append("🎬 Video (katta hajmli)")
    if post["has_audio"]:
        notes.append("🎧 Audio")
    lines = notes[:]
    if is_online_test(post):
        lines.extend(f"📝 Test havolasi: {link}" for link in post["test_links"])
    if notes:
        lines.append(f"⬇️ Yuklab olish: {post['link']}")
    else:
        lines.append(f"Manba: {post['link']}")
    return "\n".join(lines)


class Bot:
    def __init__(self, token: str, chat_id: str):
        self.base = f"https://api.telegram.org/bot{token}"
        self.chat_id = chat_id

    def _call(self, method: str, data: dict[str, Any], files: dict[str, Any] | None = None) -> bool:
        if DRY_RUN:
            log.info("[DRY_RUN] %s: %s", method, str(data)[:300])
            return True
        for attempt in range(3):
            resp = requests.post(f"{self.base}/{method}", data=data, files=files, timeout=120)
            if resp.ok:
                return True
            if resp.status_code == 429:
                wait = resp.json().get("parameters", {}).get("retry_after", 5)
                time.sleep(int(wait) + 1)
                continue
            log.warning("Bot API %s xatosi: %s", method, resp.text[:300])
            return False
        return False

    def send_text(self, text: str) -> bool:
        ok = True
        for i in range(0, len(text), 4000):
            ok &= self._call("sendMessage", {
                "chat_id": self.chat_id,
                "text": text[i:i + 4000],
                "disable_web_page_preview": "true",
            })
        return ok

    def send_photos(self, photos: list[bytes], caption: str) -> bool:
        if len(photos) == 1:
            return self._call("sendPhoto", {"chat_id": self.chat_id, "caption": caption},
                              files={"photo": ("photo.jpg", photos[0], "image/jpeg")})
        media, files = [], {}
        for i, img in enumerate(photos[:10]):
            item = {"type": "photo", "media": f"attach://p{i}"}
            if i == 0:
                item["caption"] = caption
            media.append(item)
            files[f"p{i}"] = (f"p{i}.jpg", img, "image/jpeg")
        return self._call("sendMediaGroup", {"chat_id": self.chat_id, "media": json.dumps(media)}, files=files)

    def send_video(self, video: bytes, caption: str) -> bool:
        return self._call("sendVideo", {"chat_id": self.chat_id, "caption": caption, "supports_streaming": "true"},
                          files={"video": ("video.mp4", video, "video/mp4")})


def publish(bot: Bot, passport: str, post: dict[str, Any], image_action: str,
            photo_bytes: list[bytes]) -> bool:
    # Video: kichik bo'lsa o'zi yuboriladi
    video_bytes = None
    for v in post["videos"]:
        video_bytes = download(v["url"], VIDEO_MAX_BYTES)
        if video_bytes:
            break

    full_text = passport + "\n\n" + attachment_notes(post, video_sent=bool(video_bytes))

    def with_caption(send_fn, payload) -> bool:
        if len(full_text) <= 1024:
            return send_fn(payload, full_text)
        first_line = full_text.splitlines()[0]
        return send_fn(payload, first_line) and bot.send_text(full_text)

    if video_bytes:
        return with_caption(bot.send_video, video_bytes)
    if photo_bytes and image_action in ("KEEP_IMAGE", "MANUAL_CHECK"):
        return with_caption(bot.send_photos, photo_bytes)
    return bot.send_text(full_text)


# ---------------------------------------------------------------------------
# 7. Asosiy sikl
# ---------------------------------------------------------------------------
def process_post(post: dict[str, Any], state: dict[str, Any], gemini: genai.Client, bot: Bot) -> str:
    """Natija: 'sent', 'skipped' yoki 'retry' (Gemini/bot xatosi, keyingi safar qayta uriniladi)."""
    raw_text = post["text"]
    if post["poll"]:
        raw_text = (raw_text + "\n\n❓ " + post["poll"]["question"] + "\n" +
                    "\n".join(f"• {o}" for o in post["poll"]["options"])).strip()
    text = strip_channel_signature(raw_text)
    has_media = bool(post["photos"] or post["videos"] or post["too_big_media"] or post["documents"]
                     or post["has_audio"] or post["poll"])
    tag = f"@{post['channel']} #{post['id']}"

    if text and has_hard_block(text):
        log.info("%s: qattiq blok bilan rad etildi.", tag)
        return "skipped"
    online_test = is_online_test(post)
    if not has_media and not online_test and len(text) < 40:
        log.info("%s: juda qisqa matn, o'tkazib yuborildi.", tag)
        return "skipped"

    # Onlayn test e'lonlarining matni ko'pincha bir xil, lekin har biri alohida test
    text_hash = compute_text_hash(text) if text and not online_test else ""
    if text_hash and text_hash in state["seen_text_hashes"]:
        log.info("%s: matn dublikati.", tag)
        return "skipped"
    file_sigs = [compute_file_signature(d["name"], d["size"]) for d in post["documents"]]
    if file_sigs and all(s in state["seen_file_sigs"] for s in file_sigs):
        log.info("%s: fayl dublikati.", tag)
        return "skipped"

    photo_bytes = [b for b in (download(u, PHOTO_MAX_BYTES) for u in post["photos"][:10]) if b]
    gemini_images = photo_bytes[:3] or [
        b for b in (download(v["thumb"], PHOTO_MAX_BYTES) for v in post["videos"][:1]) if b
    ]

    result = analyze_with_gemini(gemini, describe_post_for_gemini(post, text), gemini_images)
    time.sleep(GEMINI_PAUSE_SEC)
    if result is None:
        return "retry"
    if not result.get("keep"):
        log.info("%s: Gemini rad etdi (%s).", tag, result.get("category"))
        return "skipped"

    passport = format_passport(result, post)
    if not publish(bot, passport, post, result.get("image_action", "TEXT_ONLY"), photo_bytes):
        return "retry"

    if text_hash:
        state["seen_text_hashes"].append(text_hash)
    state["seen_file_sigs"].extend(file_sigs)
    log.info("%s: yopiq kanalga joylandi (%s).", tag, result.get("category"))
    time.sleep(2)
    return "sent"


def main() -> None:
    gemini = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    bot = Bot(os.environ.get("BOT_TOKEN", "").strip(), os.environ.get("TARGET_CHANNEL_ID", "").strip())
    state = load_state()
    total = 0

    for channel in DONOR_CHANNELS:
        last_id = int(state["last_ids"].get(channel, 0))
        try:
            posts = fetch_new_posts(channel, last_id)
        except requests.RequestException as exc:
            log.error("@%s sahifasini o'qib bo'lmadi: %s", channel, exc)
            continue
        if not posts:
            log.info("@%s: yangi post yo'q (yoki kanalning veb-sahifasi yopiq).", channel)
            continue

        for post in posts:
            status = process_post(post, state, gemini, bot)
            if status == "retry":
                log.warning("@%s #%s: xato, keyingi safar qayta uriniladi.", channel, post["id"])
                break
            state["last_ids"][channel] = post["id"]
            total += status == "sent"
        save_state(state)

    save_state(state)
    log.info("Yakunlandi. Jami yopiq kanalga joylangan postlar: %d", total)


if __name__ == "__main__":
    main()
