SKLAD - BACKEND (Django)

Kerak: Python 3.10+ (internet kerak)

1. Windows: start.bat ni ikki marta bosing. U kutubxonalarni o'rnatadi, bazani tayyorlaydi,
   Telegram botni alohida oynada va serverni ishga tushiradi. Ikkala oyna ochiq tursin.
2. Saytda "Telegram orqali" bo'limida bot nomi chiqadi. Botga /start yuboring, bot 6 xonali kod beradi.
3. Kodni saytga kiriting. Birinchi marta bo'lsa, ismingiz, login va parolingizni o'zingiz tanlaysiz.
   BIRINCHI bo'lib ro'yxatdan o'tgan odam avtomatik ADMIN bo'ladi.
4. Keyingi odamlar ham shunday ro'yxatdan o'tadi, ular "tasdiq kutilmoqda" holatida turadi.
   Admin "Xodimlar" bo'limida ularga rol berib tasdiqlaydi (botdan xabar boradi).
5. Keyin hamma o'z logini va paroli bilan, yoki Telegram kodi bilan kira oladi.

Muhim:
- Eski baza (db.sqlite3) bo'lsa, undagi odamlar qoladi va "birinchi odam admin" qoidasi ishlamaydi.
  Yangi papkada boshlang yoki bazani o'chiring. Yoki mavjud loginni admin qiling:
      venv\Scripts\activate
      python manage.py makeadmin LOGIN
- Parolni unutsangiz:  python manage.py changepassword LOGIN

Mac/Linux:
   python3 -m venv venv && source venv/bin/activate
   pip install -r requirements.txt
   python manage.py makemigrations restapper && python manage.py migrate
   python manage.py runbot &            (Telegram bot)
   python manage.py runserver 0.0.0.0:8000

Tekshirish (ixtiyoriy):  python manage.py test   (tovar qo'shish, sotish, qoldiq, qarz va hisobot mosligini tekshiradi)
Brauzerda http://127.0.0.1:8000/api/products/ ni ochsangiz, tepadagi "Log in" orqali o'z login-parolingiz bilan kirasiz va tovarni shu yerdan ham qo'shishingiz mumkin.

Telegram bot tokeni .env faylida (TELEGRAM_BOT_TOKEN). Admin va omborchiga tovar tugayotganda xabar,
adminga har kuni 21:00 da hisobot boradi. Botga tovar nomini yozsangiz, qoldiq va narxni aytadi.

Telefondan ochish: telefon va kompyuter bir xil Wi-Fi'da bo'lsin, telefon brauzerida
http://KOMPYUTER_IP:5173 ni oching (IP ni  ipconfig  bilan bilasiz). Windows xavfsizlik oynasi chiqsa "Ruxsat berish" ni bosing.
Kamera orqali shtrix-kod o'qish telefonda faqat https yoki localhost'da ishlaydi; oddiy Wi-Fi manzilda kodni qo'lda kiritasiz.

QARZDORLARGA ESLATMA (Telegram orqali)
- Mijozni botga ulash: "Kontragentlar" bo'limida mijoz yonidagi "Ulash" tugmasi (yoki Qarz daftarida "Eslatma" tugmasi)
  bir martalik havola beradi. Havolani mijozga yuboring, u bosib "Start" desa ulanadi.
- Muddati o'tgan qarz bo'lsa, bot har kuni REMINDER_HOUR (standart 10:00) da mijozga xabar yuboradi.
  Bir mijozga REMINDER_EVERY_DAYS kundan (standart 3) tez-tez yuborilmaydi.
- Qo'lda: Qarz daftarida "Eslatma" (bitta qarz) yoki "Hammasiga eslatma" (muddati o'tganlar).
- Ulanmagan mijozlarga xabar bormaydi, ularning ro'yxati adminga yuboriladi.
- Mijoz botga /qarz yozib, faqat o'z qarzini ko'radi.
- .env: SHOP_NAME (xabardagi do'kon nomi), REMINDER_HOUR, REMINDER_EVERY_DAYS.
- Yangilash: yangi zipni eski papka ustiga ochsangiz ma'lumotlar saqlanadi, start.bat bazani o'zi yangilaydi.

SERVERGA (RAILWAY) JOYLASH
Batafsil qo'llanma: RAILWAY-QOLLANMA.txt (loyiha papkasida).
