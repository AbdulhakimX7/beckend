"""Qarzdorlarga Telegram orqali eslatma va mijozni botga ulash."""
import os
import re
import secrets
import time
from datetime import timedelta

from django.db.models import F
from django.utils import timezone

from . import telegram as tg
from .models import Debt, Party
from .reports import money

MAX_LINES = 8


def shop_name():
    return os.environ.get("SHOP_NAME", "").strip() or "Sklad"


def every_days():
    try:
        return max(1, int(os.environ.get("REMINDER_EVERY_DAYS", "3")))
    except ValueError:
        return 3


def open_debts():
    return Debt.objects.select_related("party").filter(party__kind=Party.CUSTOMER, paid__lt=F("amount"))


def _lines(debts):
    today = timezone.localdate()
    lines = []
    for d in debts[:MAX_LINES]:
        line = f"• {money(d.remaining)} so'm"
        if d.due_date:
            line += f" (muddat: {d.due_date:%d.%m.%Y}"
            if d.is_overdue:
                line += f", {(today - d.due_date).days} kun o'tgan"
            line += ")"
        lines.append(line)
    if len(debts) > MAX_LINES:
        lines.append(f"…va yana {len(debts) - MAX_LINES} ta")
    lines += ["", f"Jami: {money(sum(d.remaining for d in debts))} so'm"]
    return lines


def reminder_text(party, debts):
    late = any(d.is_overdue for d in debts)
    head = "muddati o'tgan qarzingiz bor" if late else "qarzingiz haqida eslatma"
    return "\n".join(
        [f"Assalomu alaykum, {party.name}!", "", f"{shop_name()} do'konidan: {head}.", ""]
        + _lines(debts)
        + ["", "Iltimos, imkon qadar tezroq to'lang. Rahmat!"]
    )


def customer_debts_text(chat_id):
    """Mijoz botga /qarz yozganda: faqat o'zining qarzlari."""
    parties = list(Party.objects.filter(telegram_chat_id=str(chat_id), kind=Party.CUSTOMER))
    debts = list(open_debts().filter(party__in=parties).order_by("due_date", "id"))
    if not debts:
        return "Sizda qarz yo'q. Rahmat!"
    return "\n".join([f"{shop_name()} do'konidagi qarzingiz:", ""] + _lines(debts))


def send_reminder(party, debts):
    """"sent" | "not_linked" | "no_bot" | "failed" """
    if not tg.token():
        return "no_bot"
    if not party.telegram_chat_id:
        return "not_linked"
    if not tg.send(party.telegram_chat_id, reminder_text(party, debts)):
        return "failed"
    Debt.objects.filter(pk__in=[d.pk for d in debts]).update(last_reminded=timezone.localdate())
    return "sent"


def run_reminders():
    """Muddati o'tgan qarzi bor har bir mijozga bitta xabar. Yaqinda eslatilganlarga qayta yuborilmaydi."""
    today = timezone.localdate()
    gap = timedelta(days=every_days())
    by_party = {}
    for d in open_debts().filter(due_date__lt=today).order_by("due_date", "id"):
        by_party.setdefault(d.party_id, []).append(d)

    result = {"sent": 0, "skipped": 0, "not_linked": [], "failed": [], "no_bot": False}
    for debts in by_party.values():
        if all(d.last_reminded and today - d.last_reminded < gap for d in debts):
            result["skipped"] += 1
            continue
        party = debts[0].party
        status = send_reminder(party, debts)
        if status == "sent":
            result["sent"] += 1
            time.sleep(0.05)  # Telegram tezlik chegarasi
        elif status == "not_linked":
            result["not_linked"].append(party.name)
        elif status == "no_bot":
            result["no_bot"] = True
            break
        else:
            result["failed"].append(party.name)
    return result


def summary_text(r):
    lines = ["🔔 Qarz eslatmalari"]
    if r["sent"]:
        lines.append(f"✅ Yuborildi: {r['sent']} ta mijozga")
    if r["not_linked"]:
        lines.append("⚠️ Telegramga ulanmagan (eslatma bormadi): " + ", ".join(r["not_linked"][:10]))
    if r["failed"]:
        lines.append("❌ Yuborib bo'lmadi (botni bloklagan bo'lishi mumkin): " + ", ".join(r["failed"][:10]))
    return "\n".join(lines)


# ---------- mijozni botga ulash ----------
def link_url(party):
    """Yangi bir martalik havola yaratadi (oldingisi bekor bo'ladi). Bot sozlanmagan bo'lsa bo'sh qaytadi."""
    username = tg.bot_username()
    if not username:
        return ""
    party.link_token = secrets.token_hex(6)
    party.save(update_fields=["link_token"])
    return f"https://t.me/{username}?start=c_{party.link_token}"


def link_party(token, chat_id):
    """Botdan kelgan havola bo'yicha mijozni ulaydi. Havola bir martalik."""
    token = (token or "").strip()
    if not re.fullmatch(r"[0-9a-f]{12}", token):
        return None
    party = Party.objects.filter(link_token=token, kind=Party.CUSTOMER).first()
    if not party:
        return None
    party.telegram_chat_id = str(chat_id)
    party.link_token = ""
    party.save(update_fields=["telegram_chat_id", "link_token"])
    return party
