"""Telegram Bot API bilan oddiy ishlash (faqat requests kutubxonasi)."""
import os
import threading

import requests

API = "https://api.telegram.org/bot{token}/{method}"


def token():
    return os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()


def call(method, timeout=35, **data):
    if not token():
        return None
    try:
        response = requests.post(API.format(token=token(), method=method), json=data, timeout=timeout)
        return response.json()
    except Exception:
        return None


def send(chat_id, text, timeout=10):
    """Xabar yuboradi. Muvaffaqiyatli bo'lsa True (mijoz botni bloklagan bo'lsa False)."""
    result = call("sendMessage", timeout=timeout, chat_id=chat_id, text=text)
    return bool(result and result.get("ok"))


_bot = {}


def bot_username():
    if "username" not in _bot:
        result = call("getMe", timeout=8)
        if result and result.get("ok"):
            _bot["username"] = result["result"].get("username", "")
    return _bot.get("username", "")


def notify_roles(roles, text):
    """Berilgan rollardagi, botga ulangan xodimlarga xabar yuboradi (fon rejimida)."""
    from .models import Profile

    if not token():
        return
    ids = list(
        Profile.objects.filter(role__in=roles).exclude(telegram_chat_id="").values_list("telegram_chat_id", flat=True)
    )
    if ids:
        threading.Thread(target=lambda: [send(i, text) for i in ids], daemon=True).start()


def send_async(chat_id, text):
    threading.Thread(target=send, args=(chat_id, text), daemon=True).start()
