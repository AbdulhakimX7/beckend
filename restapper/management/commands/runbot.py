import os
import secrets
import time
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.db.models import Q
from django.utils import timezone

from restapper import reminders
from restapper import telegram as tg
from restapper.models import ADMIN, PENDING, LoginCode, Party, Product, Profile, get_role
from restapper.reports import build_summary, money, summary_text

HELP = (
    "Buyruqlar:\n"
    "• /start yoki /kod: saytga kirish kodini olish\n"
    "• Tovar nomi yoki shtrix-kodini yozing: qoldiq va narxni ko'rsataman\n"
    "• /kam: tugayotgan tovarlar\n"
    "• /hisobot: bugungi hisobot (faqat admin)"
)


def make_code(chat_id, name):
    now = timezone.now()
    LoginCode.objects.filter(created_at__lt=now - timedelta(hours=1)).delete()
    LoginCode.objects.filter(chat_id=str(chat_id), used=False).update(used=True)  # eski kodlar bekor
    while True:
        code = f"{secrets.randbelow(10 ** 6):06d}"
        if not LoginCode.objects.filter(code=code, used=False).exists():
            break
    LoginCode.objects.create(code=code, chat_id=str(chat_id), tg_name=name[:100])
    return code


class Command(BaseCommand):
    help = "Telegram botni ishga tushiradi"

    def handle(self, *args, **options):
        if not tg.token():
            self.stderr.write("TELEGRAM_BOT_TOKEN topilmadi (.env faylini tekshiring).")
            return
        me = tg.call("getMe")
        if not me or not me.get("ok"):
            self.stderr.write("Bot tokeni noto'g'ri yoki internet yo'q.")
            return
        self.stdout.write(f"Bot ishlayapti: @{me['result'].get('username')}  (to'xtatish: Ctrl+C)")
        tg.call("deleteWebhook")

        hour = int(os.environ.get("DAILY_REPORT_HOUR", "21"))
        now = timezone.localtime()
        last_report = now.date() if now.hour >= hour else None
        remind_hour = int(os.environ.get("REMINDER_HOUR", "10"))
        last_remind = None  # qayta ishga tushsa ham ikki marta yuborilmaydi: Debt.last_reminded saqlaydi
        offset = None

        while True:
            close_old_connections()
            now = timezone.localtime()
            if now.hour >= hour and last_report != now.date():
                last_report = now.date()
                tg.notify_roles((ADMIN,), summary_text(build_summary(7)))
            if now.hour >= remind_hour and last_remind != now.date():
                last_remind = now.date()
                try:
                    outcome = reminders.run_reminders()
                    if outcome["sent"] or outcome["not_linked"] or outcome["failed"]:
                        tg.notify_roles((ADMIN,), reminders.summary_text(outcome))
                except Exception as exc:
                    self.stderr.write(f"Eslatma xatosi: {exc}")

            params = {"timeout": 25, "allowed_updates": ["message"]}
            if offset:
                params["offset"] = offset
            result = tg.call("getUpdates", **params)
            if not result or not result.get("ok"):
                time.sleep(3)
                continue
            for update in result["result"]:
                offset = update["update_id"] + 1
                try:
                    self.handle_message(update.get("message") or {})
                except Exception as exc:  # bot to'xtab qolmasin
                    self.stderr.write(f"Xatolik: {exc}")

    def handle_message(self, msg):
        text = (msg.get("text") or "").strip()
        chat = msg.get("chat") or {}
        chat_id = chat.get("id")
        if not text or not chat_id:
            return
        reply = lambda t: tg.send(chat_id, t)  # noqa: E731
        parts = text.split()
        cmd = parts[0].split("@")[0].lower() if text.startswith("/") else ""

        if cmd == "/start" and len(parts) > 1 and parts[1].startswith("c_"):
            party = reminders.link_party(parts[1][2:], chat_id)
            if not party:
                return reply("Havola eskirgan yoki allaqachon ishlatilgan. Do'kondan yangi havola so'rang.")
            return reply(
                f"✅ Rahmat, {party.name}! Endi {reminders.shop_name()} do'konidan qarz eslatmalari shu yerga keladi.\n"
                "Qarzingizni ko'rish: /qarz"
            )

        is_customer = Party.objects.filter(telegram_chat_id=str(chat_id), kind=Party.CUSTOMER).exists()
        if cmd == "/qarz":
            if not is_customer:
                return reply("Siz mijoz sifatida ulanmagansiz. Do'kondan havola so'rang.")
            return reply(reminders.customer_debts_text(chat_id))

        if cmd in ("/start", "/kod", "/code"):
            name = (msg.get("from") or {}).get("first_name") or chat.get("first_name") or ""
            code = make_code(chat_id, name)
            return reply(
                f"🔐 Kirish kodingiz: {code}\n\n"
                "Saytdagi «Telegram orqali kirish» oynasiga shu kodni kiriting.\n"
                "Kod 5 daqiqa amal qiladi. Uni hech kimga bermang!\n\n"
                "Saytga yangi bo'lsangiz, kodni kiritgach ismingiz, login va parolingizni o'zingiz tanlaysiz."
            )

        profile = Profile.objects.filter(telegram_chat_id=str(chat_id)).select_related("user").first()
        if cmd == "/link":  # login-parol bilan ro'yxatdan o'tgan hisobni ulash (Profil bo'limidan kod)
            code = parts[1].upper() if len(parts) > 1 else ""
            target = Profile.objects.filter(link_code=code).first() if code else None
            if not target:
                return reply("Kod noto'g'ri. Saytda Profil bo'limidan yangi kod oling.")
            Profile.objects.filter(telegram_chat_id=str(chat_id)).update(telegram_chat_id="")
            target.telegram_chat_id = str(chat_id)
            target.link_code = ""
            target.save()
            return reply(f"✅ Ulandi: {target.user.first_name or target.user.username}.\n\n{HELP}")

        if not profile and is_customer:
            return reply("Bu bot do'kon xodimlari uchun. Siz bu yerda qarz eslatmalarini olasiz. Qarzingiz: /qarz")
        if not profile:
            return reply("Avval saytga kiring: /start yuboring, bot kod beradi. Kodni saytda kiriting.")
        role = get_role(profile.user)
        if role == PENDING:
            return reply("Hisobingiz hali admin tomonidan tasdiqlanmagan. Tasdiqlangach xabar beraman.")

        if cmd == "/help":
            return reply(HELP)
        if cmd == "/kam":
            items = [p for p in Product.objects.all() if p.quantity <= p.min_quantity]
            items.sort(key=lambda p: p.quantity)
            if not items:
                return reply("Hamma tovar yetarli ✅")
            return reply("⚠️ Tugayotgan tovarlar:\n" + "\n".join(f"• {p.name}: {p.quantity:g} {p.unit}" for p in items[:30]))
        if cmd == "/hisobot":
            if role != ADMIN:
                return reply("Hisobot faqat admin uchun.")
            return reply(summary_text(build_summary(7)))
        if cmd:
            return reply(HELP)

        found = Product.objects.filter(Q(name__icontains=text) | Q(barcode=text))[:10]
        if not found:
            return reply("Hech narsa topilmadi.")
        reply("\n\n".join(
            f"📦 {p.name}\nQoldiq: {p.quantity:g} {p.unit}\nNarxi: {money(p.sell_price)} so'm" for p in found
        ))
