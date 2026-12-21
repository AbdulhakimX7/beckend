from decimal import Decimal

from django.contrib.auth.models import User
from rest_framework import serializers

from .models import ROLES, Debt, Movement, Party, Payment, Product, get_role


class RoleAwareSerializer(serializers.ModelSerializer):
    """Hide selected fields from users with specific roles."""

    hidden_by_role = {}

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get("request")
        role = get_role(request.user) if request else None
        for field in self.hidden_by_role.get(role, ()):
            data.pop(field, None)
        return data


class ProductSerializer(RoleAwareSerializer):
    hidden_by_role = {"seller": ("buy_price",)}

    class Meta:
        model = Product
        fields = ["id", "name", "category", "barcode", "unit", "buy_price",
                  "sell_price", "quantity", "min_quantity"]
        extra_kwargs = {
            "buy_price": {"min_value": Decimal("0")},
            "sell_price": {"min_value": Decimal("0")},
            "quantity": {"min_value": Decimal("0")},
            "min_quantity": {"min_value": Decimal("0")},
        }

    def validate_barcode(self, value):
        value = value.strip()
        if value:
            qs = Product.objects.filter(barcode=value)
            if self.instance:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError("Bu shtrix-kod boshqa tovarda bor.")
        return value

    def create(self, validated_data):
        product = super().create(validated_data)
        if product.quantity > 0:
            request = self.context.get("request")
            Movement.objects.create(
                product=product, kind=Movement.IN, amount=product.quantity,
                price=product.buy_price, cost=product.buy_price,
                note="Boshlang'ich qoldiq",
                created_by=request.user if request else None,
            )
        return product

    def update(self, instance, validated_data):
        validated_data.pop("quantity", None)
        return super().update(instance, validated_data)


class MovementSerializer(RoleAwareSerializer):
    hidden_by_role = {"seller": ("cost",), "storekeeper": ("cost",)}
    product_name = serializers.CharField(source="product.name", read_only=True)
    unit = serializers.CharField(source="product.unit", read_only=True)
    party_name = serializers.SerializerMethodField()
    user_name = serializers.SerializerMethodField()

    class Meta:
        model = Movement
        fields = ["id", "product", "product_name", "unit", "kind", "amount",
                  "price", "cost", "party_name", "user_name", "note", "created_at"]

    def get_party_name(self, obj):
        return obj.party.name if obj.party_id else ""

    def get_user_name(self, obj):
        return (obj.created_by.first_name or obj.created_by.username) if obj.created_by_id else ""


class PartySerializer(RoleAwareSerializer):
    hidden_by_role = {"seller": ("balance",), "storekeeper": ("balance",)}
    balance = serializers.SerializerMethodField()
    telegram_linked = serializers.SerializerMethodField()

    class Meta:
        model = Party
        fields = ["id", "name", "phone", "kind", "balance", "telegram_linked"]

    def get_telegram_linked(self, obj):
        return bool(obj.telegram_chat_id)

    def get_balance(self, obj):
        return sum((debt.remaining for debt in obj.debts.all()), Decimal("0"))


class PaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payment
        fields = ["id", "amount", "note", "created_at"]


class DebtSerializer(serializers.ModelSerializer):
    party_name = serializers.CharField(source="party.name", read_only=True)
    party_kind = serializers.CharField(source="party.kind", read_only=True)
    party_phone = serializers.CharField(source="party.phone", read_only=True)
    party_telegram = serializers.SerializerMethodField()
    remaining = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    overdue = serializers.BooleanField(source="is_overdue", read_only=True)
    payments = PaymentSerializer(many=True, read_only=True)

    class Meta:
        model = Debt
        fields = ["id", "party", "party_name", "party_kind", "party_phone",
                  "party_telegram", "amount", "paid", "remaining", "overdue",
                  "note", "due_date", "last_reminded", "created_at", "payments"]
        read_only_fields = ["paid", "created_at", "last_reminded"]
        extra_kwargs = {"amount": {"min_value": Decimal("0.01")}}

    def get_party_telegram(self, obj):
        return bool(obj.party.telegram_chat_id)


class UserSerializer(serializers.ModelSerializer):
    role = serializers.ChoiceField(choices=ROLES, source="profile.role")
    approved = serializers.BooleanField(source="profile.approved", required=False)
    full_name = serializers.CharField(source="first_name", required=False, allow_blank=True)
    password = serializers.CharField(write_only=True, required=False, min_length=6)
    telegram_linked = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "username", "full_name", "role", "approved",
                  "password", "telegram_linked"]

    def get_telegram_linked(self, obj):
        profile = getattr(obj, "profile", None)
        return bool(profile and profile.telegram_chat_id)

    def create(self, validated_data):
        profile = validated_data.pop("profile", {})
        password = validated_data.pop("password", None)
        if not password:
            raise serializers.ValidationError({
                "password": "Parol kiriting (kamida 6 belgi)."
            })
        user = User(**validated_data)
        user.set_password(password)
        user.save()
        user.profile.role = profile.get("role", "seller")
        user.profile.approved = profile.get("approved", True)
        user.profile.save()
        return user

    def update(self, instance, validated_data):
        profile = validated_data.pop("profile", {})
        password = validated_data.pop("password", None)
        for key, value in validated_data.items():
            setattr(instance, key, value)
        if password:
            instance.set_password(password)
        instance.save()
        for key in ("role", "approved"):
            if key in profile:
                setattr(instance.profile, key, profile[key])
        instance.profile.save()
        return instance
