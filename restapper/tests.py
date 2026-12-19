from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from . import reminders
from . import telegram as tg
from .management.commands.runbot import Command as BotCommand
from .models import Debt, LoginCode, Movement, Party, Product, Profile


class HermeticTestCase(TestCase):
    """Testlar hech qachon haqiqiy Telegramga chiqmaydi: barcha chaqiruvlar self.tg_calls ga yoziladi."""

    def setUp(self):
        super().setUp()
        cache.clear()  # kirish urinishlari cheklovi testlar orasida to'planmasin
        self.tg_calls = []

        def fake_call(method, timeout=35, **data):
            self.tg_calls.append((method, data))
            if method == "getMe":
                return {"ok": True, "result": {"username": "test_bot"}}
            return {"ok": True, "result": {}}

        def fake_notify(roles, text):
            chats = Profile.objects.filter(role__in=roles).exclude(telegram_chat_id="")
            for chat in chats.values_list("telegram_chat_id", flat=True):
                tg.send(chat, text)

        tg._bot.clear()
        # soxta token: testlar .env dagi haqiqiy tokenga bog'liq bo'lmasin (tarmoqqa baribir chiqilmaydi)
        env = patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "test-token"})
        env.start()
        self.addCleanup(env.stop)
        for target, fake in (
            ("restapper.telegram.call", fake_call),
            ("restapper.telegram.notify_roles", fake_notify),
            ("restapper.telegram.send_async", lambda chat, text: tg.send(chat, text)),
        ):
            patcher = patch(target, side_effect=fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def messages(self):
        """[(chat_id, matn)] yuborilgan xabarlar."""
        return [(d["chat_id"], d["text"]) for m, d in self.tg_calls if m == "sendMessage"]


class StockFlowTests(HermeticTestCase):
    """Tovar qo'shish -> sotish -> qoldiq, tarix, qarz va hisobot mos kelishini tekshiradi."""

    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser("boss", password="pass1234")
        self.api = APIClient()
        self.api.force_authenticate(self.admin)

    def add_product(self, qty="10"):
        r = self.api.post("/api/products/", {
            "name": "Non", "unit": "dona", "buy_price": "2500", "sell_price": "3500",
            "quantity": qty, "min_quantity": "2",
        }, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        return r.data["id"]

    def test_add_and_sell_updates_everything(self):
        pid = self.add_product()
        self.assertEqual(Movement.objects.filter(product_id=pid, kind="in").count(), 1)

        customer = Party.objects.create(name="Karim", kind="customer")
        r = self.api.post("/api/sales/", {"items": [{"product": pid, "amount": 4}],
                                          "party": customer.id, "paid": 5000}, format="json")
        self.assertEqual(r.status_code, 200, r.content)

        self.assertEqual(Product.objects.get(pk=pid).quantity, Decimal("6.00"))
        sale = Movement.objects.get(product_id=pid, kind="sale")
        self.assertEqual((sale.amount, sale.price, sale.cost), (Decimal("4"), Decimal("3500"), Decimal("2500")))
        self.assertEqual(Debt.objects.get(party=customer).remaining, Decimal("9000"))

        report = self.api.get("/api/reports/?days=1").data
        self.assertEqual(report["today"]["revenue"], 14000.0)
        self.assertEqual(report["today"]["profit"], 4000.0)
        self.assertEqual(report["debts"]["receivable"], 9000.0)

    def test_cannot_sell_more_than_stock(self):
        pid = self.add_product("3")
        r = self.api.post("/api/sales/", {"items": [{"product": pid, "amount": 5}]}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Product.objects.get(pk=pid).quantity, Decimal("3.00"))
        self.assertFalse(Movement.objects.filter(kind="sale").exists())

    def test_stock_in_adds_quantity_and_supplier_debt(self):
        pid = self.add_product("1")
        supplier = Party.objects.create(name="Ta'minotchi", kind="supplier")
        r = self.api.post("/api/stock-in/", {"product": pid, "amount": 10, "buy_price": 2000,
                                             "party": supplier.id, "paid": 5000}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Product.objects.get(pk=pid).quantity, Decimal("11.00"))
        self.assertEqual(Debt.objects.get(party=supplier).remaining, Decimal("15000"))

    def test_seller_does_not_see_buy_price(self):
        self.add_product()
        seller = User.objects.create_user("sotuvchi", password="pass1234")
        client = APIClient()
        client.force_authenticate(seller)
        data = client.get("/api/products/").data
        self.assertTrue(data)
        self.assertNotIn("buy_price", data[0])
        self.assertEqual(client.get("/api/reports/").status_code, 403)


class TelegramAuthTests(HermeticTestCase):
    def register(self, client, code, chat, username, name, issue_code=True):
        if issue_code:  # bot kodni allaqachon bergan bo'lsa, qayta yaratilmaydi
            LoginCode.objects.create(code=code, chat_id=chat, tg_name=name)
        return client.post("/api/auth/telegram-register/", {
            "code": code, "full_name": name, "username": username, "password": "secret1"}, format="json")

    def test_first_user_is_admin_next_ones_wait_for_approval(self):
        client = APIClient()
        LoginCode.objects.create(code="123456", chat_id="111", tg_name="Aziz")
        r = client.post("/api/auth/telegram/", {"code": "123456"}, format="json")
        self.assertEqual((r.status_code, r.data.get("register")), (200, True))

        r = self.register(client, "123456", "111", "aziz", "Aziz", issue_code=False)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data["user"]["role"], "admin")
        admin_token = r.data["token"]

        # kod bir martalik
        r = client.post("/api/auth/telegram/", {"code": "123456"}, format="json")
        self.assertEqual(r.status_code, 400)

        # keyingi odam: tasdiq kutadi, ma'lumotga kira olmaydi, adminga xabar boradi
        r = self.register(client, "654321", "222", "bobur", "Bobur")
        self.assertEqual(r.data["user"]["role"], "pending")
        self.assertTrue(any("Bobur" in text for chat, text in self.messages() if chat == "111"))
        pending = APIClient()
        pending.credentials(HTTP_AUTHORIZATION="Token " + r.data["token"])
        self.assertEqual(pending.get("/api/products/").status_code, 403)
        self.assertEqual(pending.get("/api/auth/me/").data["role"], "pending")

        # admin tasdiqlaydi
        admin = APIClient()
        admin.credentials(HTTP_AUTHORIZATION="Token " + admin_token)
        bobur = User.objects.get(username="bobur")
        r = admin.patch(f"/api/users/{bobur.id}/", {"role": "seller", "approved": True}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(pending.get("/api/products/").status_code, 200)
        self.assertTrue(any("tasdiqlandi" in text for chat, text in self.messages() if chat == "222"))

    def test_existing_user_logs_in_with_code_and_password(self):
        client = APIClient()
        self.register(client, "111111", "111", "aziz", "Aziz")
        LoginCode.objects.create(code="222222", chat_id="111", tg_name="Aziz")
        r = client.post("/api/auth/telegram/", {"code": "222222"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["user"]["username"], "aziz")
        r = client.post("/api/auth/login/", {"username": "AZIZ", "password": "secret1"}, format="json")
        self.assertEqual(r.status_code, 200)
        r = client.post("/api/auth/login/", {"username": "aziz", "password": "wrong"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_expired_or_wrong_code_is_rejected(self):
        client = APIClient()
        old = LoginCode.objects.create(code="333333", chat_id="9", tg_name="X")
        LoginCode.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(minutes=6))
        for code in ("333333", "000000", "abc", ""):
            r = client.post("/api/auth/telegram/", {"code": code}, format="json")
            self.assertEqual(r.status_code, 400, code)


class DebtReminderTests(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        self.admin = User.objects.create_superuser("boss", password="pass1234")
        self.api = APIClient()
        self.api.force_authenticate(self.admin)

    def debt(self, name, chat="", days_overdue=5, amount="100000", paid="40000"):
        party = Party.objects.create(name=name, kind="customer", telegram_chat_id=chat)
        due = self.today - timedelta(days=days_overdue)
        return Debt.objects.create(party=party, amount=Decimal(amount), paid=Decimal(paid), due_date=due)

    def test_only_overdue_linked_customers_get_one_message(self):
        late = self.debt("Karim", chat="555")
        self.debt("Ali", chat="")  # ulanmagan
        self.debt("Vali", chat="777", days_overdue=-3)  # muddati hali kelmagan
        paid_up = self.debt("Sami", chat="888", paid="100000")  # to'langan
        self.assertEqual(paid_up.remaining, 0)

        result = reminders.run_reminders()
        self.assertEqual((result["sent"], result["not_linked"], result["skipped"]), (1, ["Ali"], 0))
        chats = [chat for chat, _ in self.messages()]
        self.assertEqual(chats, ["555"])
        text = self.messages()[0][1]
        self.assertIn("Karim", text)
        self.assertIn("60 000 so'm", text)  # qolgan qarz: 100 000 - 40 000
        self.assertIn("5 kun o'tgan", text)
        late.refresh_from_db()
        self.assertEqual(late.last_reminded, self.today)

        # darhol qayta ishga tushsa, ikkinchi marta yuborilmaydi
        again = reminders.run_reminders()
        self.assertEqual((again["sent"], again["skipped"]), (0, 1))
        self.assertEqual(len(self.messages()), 1)

        # 3 kundan keyin yana eslatadi
        Debt.objects.filter(pk=late.pk).update(last_reminded=self.today - timedelta(days=3))
        self.assertEqual(reminders.run_reminders()["sent"], 1)

    def test_several_debts_of_one_customer_go_in_one_message(self):
        d1 = self.debt("Karim", chat="555", amount="50000", paid="0")
        Debt.objects.create(party=d1.party, amount=Decimal("30000"), due_date=self.today - timedelta(days=1))
        self.assertEqual(reminders.run_reminders()["sent"], 1)
        self.assertEqual(len(self.messages()), 1)
        self.assertIn("80 000 so'm", self.messages()[0][1])

    def test_manual_reminder_and_permissions(self):
        linked = self.debt("Karim", chat="555")
        unlinked = self.debt("Ali")
        r = self.api.post(f"/api/debts/{linked.id}/remind/")
        self.assertEqual((r.status_code, r.data["status"]), (200, "sent"))
        r = self.api.post(f"/api/debts/{unlinked.id}/remind/")
        self.assertEqual(r.data["status"], "not_linked")

        seller = APIClient()
        seller.force_authenticate(User.objects.create_user("sotuvchi", password="pass1234"))
        self.assertEqual(seller.post(f"/api/debts/{linked.id}/remind/").status_code, 403)
        self.assertEqual(seller.post("/api/reminders/run/").status_code, 403)

        supplier = Party.objects.create(name="Ta'minotchi", kind="supplier")
        sd = Debt.objects.create(party=supplier, amount=Decimal("1000"), due_date=self.today - timedelta(days=2))
        self.assertEqual(self.api.post(f"/api/debts/{sd.id}/remind/").status_code, 400)

    def test_run_endpoint_and_report_counters(self):
        self.debt("Karim", chat="555")
        self.debt("Ali")
        r = self.api.post("/api/reminders/run/")
        self.assertEqual((r.status_code, r.data["sent"], r.data["not_linked"]), (200, 1, ["Ali"]))
        debts = self.api.get("/api/debts/?kind=customer&open=1").data
        self.assertTrue(all(d["overdue"] for d in debts))
        self.assertEqual({d["party_name"]: d["party_telegram"] for d in debts}, {"Karim": True, "Ali": False})
        report = self.api.get("/api/reports/?days=1").data["debts"]
        self.assertEqual((report["overdue_count"], report["overdue"]), (2, 120000.0))

    def test_no_bot_token_is_reported_not_crashed(self):
        self.debt("Karim", chat="555")
        with patch("restapper.telegram.token", return_value=""):
            self.assertTrue(reminders.run_reminders()["no_bot"])
        self.assertEqual(self.messages(), [])


class CustomerBotTests(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser("boss", password="pass1234")
        self.api = APIClient()
        self.api.force_authenticate(self.admin)
        self.bot = BotCommand()

    def say(self, text, chat=777, name="Karim"):
        self.tg_calls.clear()
        self.bot.handle_message({"text": text, "chat": {"id": chat}, "from": {"first_name": name}})
        return [t for _, t in self.messages()]

    def test_customer_link_is_single_use_and_customer_sees_only_own_debt(self):
        karim = Party.objects.create(name="Karim", kind="customer")
        ali = Party.objects.create(name="Ali", kind="customer", telegram_chat_id="888")
        Debt.objects.create(party=karim, amount=Decimal("90000"), due_date=timezone.localdate())
        Debt.objects.create(party=ali, amount=Decimal("12345"))

        r = self.api.post(f"/api/parties/{karim.id}/link/")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.data["link"].startswith("https://t.me/test_bot?start=c_"))
        payload = "c_" + r.data["link"].split("start=c_")[1]

        reply = self.say(f"/start {payload}")
        self.assertIn("Karim", reply[0])
        karim.refresh_from_db()
        self.assertEqual((karim.telegram_chat_id, karim.link_token), ("777", ""))

        # havola qayta ishlatilmaydi
        self.assertIn("eskirgan", self.say(f"/start {payload}", chat=999)[0])
        self.assertEqual(Party.objects.filter(telegram_chat_id="999").count(), 0)

        own = self.say("/qarz")[0]
        self.assertIn("90 000 so'm", own)
        self.assertNotIn("12 345", own)

        # mijoz xodimlar buyruqlariga kira olmaydi
        for text in ("/hisobot", "/kam", "Non"):
            self.assertIn("xodimlari uchun", self.say(text)[0])

    def test_unlinked_chat_gets_no_debt_info_and_garbage_token_is_ignored(self):
        self.assertIn("ulanmagansiz", self.say("/qarz", chat=4242)[0])
        self.assertIn("eskirgan", self.say("/start c_zzzzzzzzzzzz", chat=4242)[0])

    def test_only_admin_can_create_link_and_only_for_customers(self):
        supplier = Party.objects.create(name="Ta'minotchi", kind="supplier")
        self.assertEqual(self.api.post(f"/api/parties/{supplier.id}/link/").status_code, 400)
        customer = Party.objects.create(name="Karim", kind="customer")
        seller = APIClient()
        seller.force_authenticate(User.objects.create_user("sotuvchi", password="pass1234"))
        self.assertEqual(seller.post(f"/api/parties/{customer.id}/link/").status_code, 403)
        with patch("restapper.telegram.bot_username", return_value=""):
            self.assertEqual(self.api.post(f"/api/parties/{customer.id}/link/").status_code, 400)

    def test_unlink(self):
        customer = Party.objects.create(name="Karim", kind="customer", telegram_chat_id="555")
        self.assertEqual(self.api.post(f"/api/parties/{customer.id}/unlink/").status_code, 200)
        customer.refresh_from_db()
        self.assertEqual(customer.telegram_chat_id, "")
