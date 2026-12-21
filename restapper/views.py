import logging
import re
import secrets
import string
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.db.models import F, ProtectedError
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import mixins, viewsets
from rest_framework.authtoken.models import Token
from rest_framework.decorators import (action, api_view, authentication_classes, permission_classes,
                                       throttle_classes)
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.throttling import AnonRateThrottle
from rest_framework.response import Response
from rest_framework.views import APIView

from . import reminders
from . import telegram as tg
from .models import (ADMIN, ALL_ROLES, SELLER, STOREKEEPER, Debt, LoginCode, Movement, Party, Payment,
                     Product, Profile, get_role)
from .reports import build_summary
from .serializers import (DebtSerializer, MovementSerializer, PartySerializer, ProductSerializer, UserSerializer)

logger = logging.getLogger(__name__)

ADMIN_ONLY = (ADMIN,)
STAFF = (ADMIN, STOREKEEPER)


# ---------- yordamchilar ----------
def fail(message):
    raise ValidationError({"detail": message})


def dec(value, label="Qiymat"):
    try:
        number = Decimal(str(value).replace(",", ".").strip())
        if not number.is_finite():
            raise InvalidOperation
        return number.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        fail(f"{label} noto'g'ri.")


def low_stock_alert(product, before):
    """Qoldiq minimal darajadan pastga tushganda admin va omborchiga Telegram'da xabar."""
    if product.quantity <= product.min_quantity < before:
        text = f"⚠️ {product.name} tugayapti!\nQoldiq: {product.quantity:g} {product.unit}"
        transaction.on_commit(lambda: tg.notify_roles(STAFF, text))


def user_payload(user):
    profile = getattr(user, "profile", None)
    return {
        "id": user.id,
        "username": user.username,
        "full_name": user.first_name,
        "role": get_role(user),
        "telegram_linked": bool(profile and profile.telegram_chat_id),
    }


class HasRole(BasePermission):
    def __init__(self, roles):
        self.roles = roles

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and get_role(request.user) in self.roles)


class RoleMixin:
    """roles = {"action": (rollar)}; ko'rsatilmagan amal uchun default_roles."""

    roles = {}
    default_roles = ALL_ROLES

    def get_permissions(self):
        return [HasRole(self.roles.get(getattr(self, "action", None), self.default_roles))]


class ProtectedDeleteMixin:
    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            fail("Bunga bog'liq yozuvlar (harakat yoki qarz) bor, o'chirib bo'lmaydi.")


# ---------- kirish ----------
CODE_TTL = timedelta(minutes=5)


class AuthThrottle(AnonRateThrottle):
    scope = "auth"
    rate = "20/min"  # kodni tanlab topishga urinishlarga qarshi


def session_response(user):
    token, _ = Token.objects.get_or_create(user=user)
    return Response({"token": token.key, "user": user_payload(user)})


def valid_code(raw):
    code = str(raw or "").strip().replace(" ", "")
    found = None
    if re.fullmatch(r"\d{6}", code):
        found = (LoginCode.objects.filter(code=code, used=False, created_at__gte=timezone.now() - CODE_TTL)
                 .order_by("-id").first())
    if not found:
        fail("Kod noto'g'ri yoki muddati o'tgan. Botdan yangi kod oling.")
    return found


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([AuthThrottle])
def login(request):
    name = str(request.data.get("username", "")).strip()
    user = User.objects.filter(username__iexact=name).first() if name else None
    if not user or not user.is_active or not user.check_password(str(request.data.get("password", ""))):
        fail("Login yoki parol noto'g'ri.")
    return session_response(user)


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([AuthThrottle])
def telegram_login(request):
    """Botdan olingan kod bilan kirish. Telegram ulanmagan bo'lsa, ro'yxatdan o'tish so'raladi."""
    code = valid_code(request.data.get("code"))
    profile = Profile.objects.filter(telegram_chat_id=code.chat_id).select_related("user").first()
    if profile and profile.user.is_active:
        code.used = True
        code.save()
        return session_response(profile.user)
    return Response({"register": True, "name": code.tg_name})


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([AuthThrottle])
def telegram_register(request):
    """Yangi odam o'z ismi, logini va paroli bilan ro'yxatdan o'tadi (Telegram kod bilan)."""
    code = valid_code(request.data.get("code"))
    if Profile.objects.filter(telegram_chat_id=code.chat_id).exists():
        fail("Bu Telegram allaqachon ulangan. Kod bilan kiring.")
    full_name = str(request.data.get("full_name", "")).strip()[:100]
    username = str(request.data.get("username", "")).strip().lower()
    password = str(request.data.get("password", ""))
    if not full_name:
        fail("Ismingizni kiriting.")
    if not re.fullmatch(r"[a-z0-9_.@+-]{3,30}", username):
        fail("Login 3-30 belgi bo'lsin: lotin harflari, raqam va _ . - belgilar.")
    if len(password) < 6:
        fail("Parol kamida 6 belgi bo'lsin.")
    if User.objects.filter(username__iexact=username).exists():
        fail("Bu login band. Boshqasini tanlang.")

    with transaction.atomic():
        first = not User.objects.exists()  # birinchi odam avtomatik admin bo'ladi
        user = User(username=username, first_name=full_name, is_superuser=first, is_staff=first)
        user.set_password(password)
        user.save()
        profile = user.profile
        profile.telegram_chat_id = code.chat_id
        profile.role = ADMIN if first else SELLER
        profile.approved = first
        profile.save()
        code.used = True
        code.save()
    if not first:
        tg.notify_roles((ADMIN,), f"🆕 Yangi xodim ro'yxatdan o'tdi: {full_name} ({username}).\n"
                                  "Saytda «Xodimlar» bo'limida tasdiqlang.")
    return session_response(user)


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def bot_info(request):
    return Response({"username": tg.bot_username()})


@api_view(["GET"])
def me(request):
    return Response(user_payload(request.user))


@api_view(["POST"])
def logout(request):
    Token.objects.filter(user=request.user).delete()
    return Response({"ok": True})


@api_view(["POST"])
def change_password(request):
    old, new = str(request.data.get("old", "")), str(request.data.get("new", ""))
    if not request.user.check_password(old):
        fail("Eski parol noto'g'ri.")
    if len(new) < 6:
        fail("Yangi parol kamida 6 belgi bo'lsin.")
    request.user.set_password(new)
    request.user.save()
    Token.objects.filter(user=request.user).delete()
    token = Token.objects.create(user=request.user)
    return Response({"token": token.key})


@api_view(["POST"])
def telegram_code(request):
    profile = request.user.profile
    profile.link_code = "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))
    profile.save()
    return Response({"code": profile.link_code})


@api_view(["POST"])
def telegram_unlink(request):
    profile = request.user.profile
    profile.telegram_chat_id = ""
    profile.save()
    return Response({"ok": True})


# ---------- tovarlar ----------
class ProductViewSet(RoleMixin, ProtectedDeleteMixin, viewsets.ModelViewSet):
    queryset = Product.objects.all().order_by("-id")
    serializer_class = ProductSerializer
    roles = {
        "create": STAFF, "update": STAFF, "partial_update": STAFF,
        "destroy": ADMIN_ONLY, "adjust": STAFF,
    }

    def destroy(self, request, *args, **kwargs):
        """
        Mahsulotni va unga bog'langan harakat tarixini bitta transaction ichida o'chiradi.
        Faqat admin uchun ruxsat etilgan.
        """
        try:
            with transaction.atomic():
                product = self.get_object()
                product_name = product.name

                # PROTECT bilan bog'langan harakatlar avval o'chiriladi.
                Movement.objects.filter(product_id=product.pk).delete()
                product.delete()

            return Response(
                {"detail": f"{product_name} muvaffaqiyatli o'chirildi."},
                status=200,
            )
        except (ProtectedError, IntegrityError):
            logger.exception("Product delete blocked by related database records.")
            return Response(
                {"detail": "Mahsulot boshqa yozuvlarga bog'langan. Bog'liq yozuvlarni tekshiring."},
                status=400,
            )
        except Exception:
            logger.exception("Unexpected error while deleting product.")
            raise

    @action(detail=True, methods=["post"])
    def adjust(self, request, pk=None):
        """Qaytarish (omborga qaytadi) yoki yaroqsizga chiqarish."""
        kind = request.data.get("kind")
        amount = dec(request.data.get("amount"), "Miqdor")
        if kind not in (Movement.RETURN, Movement.WRITEOFF) or amount <= 0:
            fail("Amal yoki miqdor noto'g'ri.")
        with transaction.atomic():
            product = get_object_or_404(Product.objects.select_for_update(), pk=pk)
            before = product.quantity
            if kind == Movement.WRITEOFF:
                if amount > product.quantity:
                    fail(f"Omborda faqat {product.quantity:g} {product.unit} bor.")
                product.quantity -= amount
            else:
                product.quantity += amount
            product.save()
            Movement.objects.create(
                product=product, kind=kind, amount=amount,
                price=product.sell_price if kind == Movement.RETURN else 0,
                cost=product.buy_price, note=str(request.data.get("note", ""))[:200],
                created_by=request.user,
            )
            low_stock_alert(product, before)
        return Response(ProductSerializer(product, context={"request": request}).data)


class MovementViewSet(RoleMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    queryset = Movement.objects.all()
    serializer_class = MovementSerializer
    default_roles = STAFF

    def get_queryset(self):
        qs = Movement.objects.select_related("product", "party", "created_by").order_by("-id")
        params = self.request.query_params
        if params.get("kind"):
            qs = qs.filter(kind=params["kind"])
        if params.get("product"):
            qs = qs.filter(product_id=params["product"])
        return qs[:300]


# ---------- sotuv va kirim ----------
class SaleView(RoleMixin, APIView):
    def post(self, request):
        items = request.data.get("items")
        if not isinstance(items, list) or not items:
            fail("Savat bo'sh.")

        wanted = {}
        for item in items:
            try:
                pid = int(item.get("product"))
            except (TypeError, ValueError, AttributeError):
                fail("Tovar noto'g'ri.")
            amount = dec(item.get("amount"), "Miqdor")
            if amount <= 0:
                fail("Miqdor noldan katta bo'lsin.")
            price = item.get("price")
            price = dec(price, "Narx") if price not in (None, "") else None
            if price is not None and price < 0:
                fail("Narx manfiy bo'lmasin.")
            if pid in wanted:
                wanted[pid]["amount"] += amount
            else:
                wanted[pid] = {"amount": amount, "price": price}

        party = None
        if request.data.get("party"):
            party = Party.objects.filter(pk=request.data["party"]).first()
            if not party:
                fail("Mijoz topilmadi.")

        with transaction.atomic():
            products = {p.pk: p for p in Product.objects.select_for_update().filter(pk__in=wanted.keys())}
            total = Decimal("0")
            for pid, row in wanted.items():
                product = products.get(pid)
                if not product:
                    fail("Tovar topilmadi.")
                if row["amount"] > product.quantity:
                    fail(f"«{product.name}»: omborda faqat {product.quantity:g} {product.unit} bor.")
                price = row["price"] if row["price"] is not None else product.sell_price
                before = product.quantity
                product.quantity -= row["amount"]
                product.save()
                Movement.objects.create(
                    product=product, kind=Movement.SALE, amount=row["amount"], price=price,
                    cost=product.buy_price, party=party, created_by=request.user,
                )
                total += row["amount"] * price
                low_stock_alert(product, before)

            paid = dec(request.data["paid"], "To'langan summa") if request.data.get("paid") not in (None, "") else total
            if paid < 0:
                fail("To'langan summa manfiy bo'lmasin.")
            paid = min(paid, total)
            debt = total - paid
            if debt > 0:
                if not party:
                    fail("Qarzga sotish uchun mijozni tanlang.")
                Debt.objects.create(party=party, amount=debt, note=f"Sotuv ({len(wanted)} ta tovar)")
        return Response({"total": total, "paid": paid, "debt": debt})


class StockInView(RoleMixin, APIView):
    default_roles = STAFF

    def post(self, request):
        amount = dec(request.data.get("amount"), "Miqdor")
        if amount <= 0:
            fail("Miqdor noldan katta bo'lsin.")
        party = None
        if request.data.get("party"):
            party = Party.objects.filter(pk=request.data["party"]).first()
            if not party:
                fail("Yetkazib beruvchi topilmadi.")
        with transaction.atomic():
            product = get_object_or_404(Product.objects.select_for_update(), pk=request.data.get("product"))
            buy = dec(request.data["buy_price"], "Kelish narxi") if request.data.get("buy_price") not in (None, "") else product.buy_price
            if buy < 0:
                fail("Narx manfiy bo'lmasin.")
            product.buy_price = buy
            if request.data.get("sell_price") not in (None, ""):
                product.sell_price = dec(request.data["sell_price"], "Sotish narxi")
            product.quantity += amount
            product.save()
            Movement.objects.create(
                product=product, kind=Movement.IN, amount=amount, price=buy, cost=buy, party=party,
                note=str(request.data.get("note", ""))[:200], created_by=request.user,
            )
            total = amount * buy
            paid = dec(request.data["paid"], "To'langan summa") if request.data.get("paid") not in (None, "") else total
            paid = max(Decimal("0"), min(paid, total))
            if total - paid > 0:
                if not party:
                    fail("Qarzga olish uchun yetkazib beruvchini tanlang.")
                Debt.objects.create(party=party, amount=total - paid, note=f"Kirim: {product.name}")
        return Response(ProductSerializer(product, context={"request": request}).data)


# ---------- kontragentlar va qarzlar ----------
class PartyViewSet(RoleMixin, ProtectedDeleteMixin, viewsets.ModelViewSet):
    queryset = Party.objects.all()
    serializer_class = PartySerializer
    roles = {"update": ADMIN_ONLY, "partial_update": ADMIN_ONLY, "destroy": ADMIN_ONLY,
             "link": ADMIN_ONLY, "unlink": ADMIN_ONLY}

    def get_queryset(self):
        qs = Party.objects.prefetch_related("debts").order_by("name")
        if self.request.query_params.get("kind"):
            qs = qs.filter(kind=self.request.query_params["kind"])
        return qs

    def perform_create(self, serializer):
        if get_role(self.request.user) == SELLER and serializer.validated_data.get("kind") != Party.CUSTOMER:
            raise PermissionDenied("Sotuvchi faqat mijoz qo'sha oladi.")
        serializer.save()

    @action(detail=True, methods=["post"])
    def link(self, request, pk=None):
        """Mijozni Telegram botga ulash uchun bir martalik havola."""
        party = self.get_object()
        if party.kind != Party.CUSTOMER:
            fail("Faqat mijozni botga ulash mumkin.")
        url = reminders.link_url(party)
        if not url:
            fail("Bot sozlanmagan yoki internet yo'q. backend/.env dagi TELEGRAM_BOT_TOKEN ni tekshiring.")
        return Response({"link": url, "linked": bool(party.telegram_chat_id)})

    @action(detail=True, methods=["post"])
    def unlink(self, request, pk=None):
        party = self.get_object()
        party.telegram_chat_id = ""
        party.link_token = ""
        party.save(update_fields=["telegram_chat_id", "link_token"])
        return Response({"ok": True})


class DebtViewSet(RoleMixin, viewsets.ModelViewSet):
    queryset = Debt.objects.all()
    serializer_class = DebtSerializer
    default_roles = ADMIN_ONLY

    def get_queryset(self):
        qs = Debt.objects.select_related("party").prefetch_related("payments").order_by("-id")
        params = self.request.query_params
        if params.get("kind"):
            qs = qs.filter(party__kind=params["kind"])
        if params.get("open") == "1":
            qs = qs.filter(paid__lt=F("amount"))
        return qs

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        amount = dec(request.data.get("amount"), "Summa")
        with transaction.atomic():
            debt = get_object_or_404(Debt.objects.select_for_update(), pk=pk)
            if amount <= 0 or amount > debt.remaining:
                fail(f"Summa 0 dan katta va {debt.remaining:g} dan oshmasin.")
            Payment.objects.create(debt=debt, amount=amount, note=str(request.data.get("note", ""))[:200],
                                   created_by=request.user)
            debt.paid += amount
            debt.save()
        debt = Debt.objects.prefetch_related("payments").select_related("party").get(pk=debt.pk)
        return Response(DebtSerializer(debt, context={"request": request}).data)

    @action(detail=True, methods=["post"])
    def remind(self, request, pk=None):
        """Mijozga Telegram orqali qarz eslatmasi (uning barcha ochiq qarzlari bitta xabarda)."""
        debt = self.get_object()
        if debt.party.kind != Party.CUSTOMER:
            fail("Eslatma faqat mijozlarga yuboriladi.")
        if debt.remaining <= 0:
            fail("Bu qarz to'langan.")
        open_ones = list(Debt.objects.filter(party=debt.party, paid__lt=F("amount")).order_by("due_date", "id"))
        return Response({"status": reminders.send_reminder(debt.party, open_ones)})


class RemindersRunView(RoleMixin, APIView):
    """Muddati o'tgan qarzi bor barcha mijozlarga eslatma (yaqinda eslatilganlarga yuborilmaydi)."""

    default_roles = ADMIN_ONLY

    def post(self, request):
        return Response(reminders.run_reminders())


# ---------- hisobot va xodimlar ----------
class ReportView(RoleMixin, APIView):
    default_roles = ADMIN_ONLY

    def get(self, request):
        try:
            days = int(request.query_params.get("days", 7))
        except ValueError:
            days = 7
        return Response(build_summary(days))


class UserViewSet(RoleMixin, viewsets.ModelViewSet):
    queryset = User.objects.all()
    serializer_class = UserSerializer
    default_roles = ADMIN_ONLY

    def get_queryset(self):
        return User.objects.select_related("profile").order_by("id")

    def perform_update(self, serializer):
        new_role = serializer.validated_data.get("profile", {}).get("role")
        if serializer.instance == self.request.user and new_role and new_role != get_role(self.request.user):
            fail("O'z rolingizni o'zgartira olmaysiz.")
        was_approved = serializer.instance.profile.approved
        user = serializer.save()
        if not was_approved and user.profile.approved and user.profile.telegram_chat_id:
            tg.send_async(user.profile.telegram_chat_id, "✅ Hisobingiz tasdiqlandi. Endi saytga kirishingiz mumkin.")

    def destroy(self, request, *args, **kwargs):
        if self.get_object() == request.user:
            fail("O'zingizni o'chira olmaysiz.")
        return super().destroy(request, *args, **kwargs)
