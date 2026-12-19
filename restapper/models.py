from django.contrib.auth.models import User
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

ADMIN, STOREKEEPER, SELLER, PENDING = "admin", "storekeeper", "seller", "pending"
ROLES = [(ADMIN, "Admin"), (STOREKEEPER, "Omborchi"), (SELLER, "Sotuvchi")]
ALL_ROLES = (ADMIN, STOREKEEPER, SELLER)


class Profile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=12, choices=ROLES, default=SELLER)
    telegram_chat_id = models.CharField(max_length=32, blank=True, default="")
    link_code = models.CharField(max_length=12, blank=True, default="")
    approved = models.BooleanField(default=True)  # o'zi ro'yxatdan o'tganlar admin tasdiqlaguncha False

    def __str__(self):
        return f"{self.user.username} ({self.role})"


@receiver(post_save, sender=User)
def create_profile(sender, instance, created, **kwargs):
    if created:
        Profile.objects.create(user=instance, role=ADMIN if instance.is_superuser else SELLER)


def get_role(user):
    if not user or not user.is_authenticated:
        return None
    if user.is_superuser:
        return ADMIN
    profile = getattr(user, "profile", None)
    if profile is None:
        return SELLER
    return profile.role if profile.approved else PENDING


class Party(models.Model):
    CUSTOMER, SUPPLIER = "customer", "supplier"
    KINDS = [(CUSTOMER, "Mijoz"), (SUPPLIER, "Yetkazib beruvchi")]

    name = models.CharField(max_length=200)
    phone = models.CharField(max_length=40, blank=True, default="")
    kind = models.CharField(max_length=10, choices=KINDS, default=CUSTOMER)
    telegram_chat_id = models.CharField(max_length=32, blank=True, default="")  # mijoz botga ulangan bo'lsa
    link_token = models.CharField(max_length=16, blank=True, default="")  # bir martalik ulash kodi
    created_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return self.name


class Product(models.Model):
    name = models.CharField(max_length=200)
    category = models.CharField(max_length=100, blank=True, default="")
    barcode = models.CharField(max_length=64, blank=True, default="")
    unit = models.CharField(max_length=20, default="dona")
    buy_price = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    sell_price = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    quantity = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    min_quantity = models.DecimalField(max_digits=12, decimal_places=2, default=5)
    created_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return self.name


class Movement(models.Model):
    IN, SALE, RETURN, WRITEOFF = "in", "sale", "return", "writeoff"
    KINDS = [(IN, "Kirim"), (SALE, "Sotuv"), (RETURN, "Qaytarish"), (WRITEOFF, "Yaroqsiz")]

    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="movements")
    kind = models.CharField(max_length=10, choices=KINDS)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    price = models.DecimalField(max_digits=14, decimal_places=2, default=0)  # sotuv yoki kelish narxi
    cost = models.DecimalField(max_digits=14, decimal_places=2, default=0)  # o'sha paytdagi kelish narxi
    party = models.ForeignKey(Party, null=True, blank=True, on_delete=models.SET_NULL, related_name="movements")
    note = models.CharField(max_length=200, blank=True, default="")
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"{self.product} {self.kind} {self.amount}"


class Debt(models.Model):
    party = models.ForeignKey(Party, on_delete=models.PROTECT, related_name="debts")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    paid = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    note = models.CharField(max_length=200, blank=True, default="")
    due_date = models.DateField(null=True, blank=True)
    last_reminded = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    @property
    def remaining(self):
        return self.amount - self.paid

    @property
    def is_overdue(self):
        return bool(self.due_date and self.remaining > 0 and self.due_date < timezone.localdate())

    def __str__(self):
        return f"{self.party} {self.remaining}"


class Payment(models.Model):
    debt = models.ForeignKey(Debt, on_delete=models.CASCADE, related_name="payments")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    note = models.CharField(max_length=200, blank=True, default="")
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(default=timezone.now)


class LoginCode(models.Model):
    """Botga /start yuborganda beriladigan bir martalik kirish kodi (5 daqiqa)."""

    code = models.CharField(max_length=6, db_index=True)
    chat_id = models.CharField(max_length=32)
    tg_name = models.CharField(max_length=100, blank=True, default="")
    used = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)
