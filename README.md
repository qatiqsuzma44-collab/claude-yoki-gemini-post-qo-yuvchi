# Kimyo kanallaridan avtomatik yig'uvchi (sodda variant)

Bu dastur 8 ta ochiq kimyo kanalidan (`@KimyoMilliySertifikat`, `@kimyo`, `@Attestatsiyakimyo_01`, `@icc_kimyo`, `@KimyoKitoblariOlami`, `@kimyoBM`, `@AzizbekMaripov_Kimyo`, `@Kimyo_Yangiliklari`) yangi postlarni o'qiydi. Reklama, kurs e'lonlari va dublikatlarni chiqarib tashlaydi, qolganini Gemini bilan tekshirib, yopiq Telegram kanalingizga tartibli ko'rinishda yuboradi.

Dastur GitHub Actions'da **har 30 daqiqada o'zi ishlaydi**, kompyuteringiz yoqiq turishi shart emas.

## Nima ko'chiriladi

| Post turi | Yopiq kanalga nima keladi |
| :--- | :--- |
| Matnli masala, test | To'liq matn |
| Rasm, albom | Rasmlarning o'zi (formula, grafik, jadval bo'lsa) yoki rasmdagi matn |
| Kichik video (45 MB gacha) | Videoning o'zi |
| Viktorina / so'rovnoma | Savol va variantlar matn ko'rinishida |
| PDF, DOCX, audio, katta video | Nomi + asl postga havola (bosib yuklab olasiz) |
| Yuklab bo'lmaydigan test (bot, Google Forms, test sayti, himoyalangan kanal) | Test nomi va havolasi (`#Onlayn_test`) |
| Reklama, tabrik, kurs e'loni | Kelmaydi |

## Ishga tushirish (3 qadam)

### 1. Bot yarating va kanalga qo'shing
1. Telegramda **@BotFather** ga `/newbot` deb yozing, botga nom bering. U bergan **tokenni** saqlab qo'ying.
2. Botni yopiq kanalingizga **admin** qilib qo'shing (xabar yuborish huquqi bilan).

### 2. Kanal ID sini oling
1. Kanalingizga istalgan xabar yozing (masalan, "test").
2. Brauzerda shu manzilni oching (`TOKEN` o'rniga bot tokeningizni qo'ying):
   `https://api.telegram.org/botTOKEN/getUpdates`
3. Chiqqan matndan `"chat":{"id":-100...` qismini toping. **-100** bilan boshlanadigan son sizning kanal ID ingiz.

### 3. GitHub Secrets qo'shing
Repozitoriyda **Settings → Secrets and variables → Actions → New repository secret** orqali 3 ta secret kiriting:

| Secret nomi | Qiymati |
| :--- | :--- |
| `GEMINI_API_KEY` | aistudio.google.com dan olingan API kalit |
| `BOT_TOKEN` | @BotFather bergan token |
| `TARGET_CHANNEL_ID` | 2-qadamda topilgan `-100...` son |

### Sinab ko'ring
**Actions → Kimyo Kanallardan Yig'ish → Run workflow** tugmasini bosing. Birinchi safar har kanaldan oxirgi 5 ta post tekshiriladi, keyin har 30 daqiqada faqat yangilari olinadi.

## Qo'shimcha sozlamalar (shart emas)
- **Kanallar ro'yxatini o'zgartirish:** `collector.py` faylining boshidagi `DONOR_CHANNELS` ro'yxatini tahrirlang.
- **Gemini modelini tanlash:** standart holatda `gemini-3.5-flash-lite` ishlatiladi, u bepul kalit bilan kuniga 500 tagacha postni tekshira oladi (oddiy Flash bepul tarifda kuniga atigi 20 ta beradi). Boshqasini xohlasangiz, **Settings → Secrets and variables → Actions → Variables** bo'limida `GEMINI_MODEL` nomli o'zgaruvchi yarating.

## Muammo bo'lsa
- **"yangi post yo'q (yoki kanalning veb-sahifasi yopiq)"**: ba'zi kanallar veb-ko'rinishni o'chirib qo'ygan bo'ladi. Buni `https://t.me/s/KANAL_NOMI` manzilini brauzerda ochib tekshiring.
- **Bot API xatosi**: bot kanalda admin ekanini va `TARGET_CHANNEL_ID` to'g'riligini tekshiring.
- **Gemini xatosi**: API kalitni tekshiring. Post yo'qolmaydi, keyingi ishga tushishda qayta uriniladi.
