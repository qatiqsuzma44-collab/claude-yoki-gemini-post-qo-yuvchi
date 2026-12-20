# Kimyo Kanallari Avtomatik Filtr va Yig'uvchi (GitHub Actions + Gemini API)

Ushbu loyiha 6 ta o'zbekcha kimyo kanalidan (`@KimyoMilliySertifikat`, `@kimyo`, `@Attestatsiyakimyo_01`, `@icc_kimyo`, `@KimyoKitoblariOlami`, `@kimyoBM`) yangi postlarni **4 bosqichli filtr** orqali saralab, shaxsiy yopiq Telegram kanalingizga tartibli "pasport" formatida yig'ib boradi.

## Ishga tushirish (4 qadam)

### 1. Fayllarni GitHub repozitoriyga yuklang
Arxivni ochib, barcha fayllarni (`collector.py`, `requirements.txt`, `state.json`, `.github/workflows/collect.yml`) o'zingizning `claude-yoki-gemini-post-qo-yuvchi` repozitoriyngizga yuklang.
*(Eslatma: repozitoriy **Private** bo'lishi tavsiya etiladi.)*

### 2. Bir marta `TG_SESSION` oling
PDF/DOCX fayllarni va albomlarni to'liq yuklab olish uchun Telethon sessiyasi kerak bo'ladi:
1. [my.telegram.org](https://my.telegram.org) saytidan `API_ID` va `API_HASH` oling.
2. Kompyuteringizda `pip install telethon` o'rnatib, `python get_session.py` ni bir marta ishga tushiring.
3. Chiqqan uzun matnni (`TG_SESSION`) nusxalab oling.

### 3. GitHub Secrets qo'shing
Repozitoriyda **Settings → Secrets and variables → Actions → New repository secret** orqali quyidagilarni kiriting:

| Secret nomi | Qiymati |
| :--- | :--- |
| `TG_API_ID` | my.telegram.org dan olingan raqam |
| `TG_API_HASH` | my.telegram.org dan olingan hash |
| `TG_SESSION` | `get_session.py` chiqarib bergan sessiya matni |
| `GEMINI_API_KEY` | Google AI Studio dan olingan API kalit |
| `TARGET_CHANNEL_ID` | Yopiq kanalingizning `-100...` ID si |
| `BOT_TOKEN` | *(Ixtiyoriy)* `@BotFather` bot tokeni (matnli postlarni bot nomidan yuborish uchun) |

### 4. Sinab ko'ring
GitHub repozitoriyida **Actions → Kimyo Kanallardan Yig'ish → Run workflow** tugmasini bosing. Birinchi ishga tushishda har bir kanaldan oxirgi 5 tadan post tekshiriladi, keyingilarida esa har 30 daqiqada faqat yangi postlar yig'ib boriladi.
