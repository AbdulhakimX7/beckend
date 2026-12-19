from datetime import datetime, timedelta
from datetime import time as dtime
from decimal import Decimal

from django.db.models import F
from django.utils import timezone

from .models import Debt, Movement, Party, Product

ZERO = Decimal("0")


def money(value):
    return f"{int(round(float(value))):,}".replace(",", " ")


def build_summary(days=7):
    days = max(1, min(int(days), 365))
    now = timezone.localtime()
    today = now.date()
    first_day = today - timedelta(days=days - 1)
    start = timezone.make_aware(datetime.combine(first_day, dtime.min))

    series = {first_day + timedelta(days=i): [ZERO, ZERO] for i in range(days)}
    sold = {}
    period = [ZERO, ZERO]

    for m in Movement.objects.filter(created_at__gte=start).select_related("product"):
        day = timezone.localtime(m.created_at).date()
        if m.kind == Movement.SALE:
            revenue, profit = m.amount * m.price, m.amount * (m.price - m.cost)
            sold[m.product_id] = sold.get(m.product_id, ZERO) + m.amount
        elif m.kind == Movement.RETURN:
            revenue, profit = -m.amount * m.price, -m.amount * (m.price - m.cost)
            sold[m.product_id] = sold.get(m.product_id, ZERO) - m.amount
        elif m.kind == Movement.WRITEOFF:
            revenue, profit = ZERO, -m.amount * m.cost
        else:
            continue
        if day in series:
            series[day][0] += revenue
            series[day][1] += profit
        period[0] += revenue
        period[1] += profit

    products = list(Product.objects.all())
    ranked = sorted(
        ({"name": p.name, "unit": p.unit, "qty": float(sold.get(p.pk, ZERO))} for p in products),
        key=lambda x: x["qty"],
    )
    top = [r for r in reversed(ranked) if r["qty"] > 0][:5]
    least = ranked[:5]

    low = [p for p in products if 0 < p.quantity <= p.min_quantity]
    out = [p for p in products if p.quantity <= 0]
    attention = sorted(out + low, key=lambda p: p.quantity)[:10]

    receivable = payable = overdue_sum = ZERO
    overdue_count = 0
    for debt in Debt.objects.select_related("party").filter(paid__lt=F("amount")):
        if debt.party.kind == Party.CUSTOMER:
            receivable += debt.remaining
            if debt.is_overdue:
                overdue_count += 1
                overdue_sum += debt.remaining
        else:
            payable += debt.remaining

    return {
        "date": today.isoformat(),
        "days": days,
        "today": {
            "revenue": float(series[today][0]),
            "profit": float(series[today][1]),
        },
        "period": {"revenue": float(period[0]), "profit": float(period[1])},
        "series": [
            {"date": d.isoformat(), "revenue": float(v[0]), "profit": float(v[1])} for d, v in sorted(series.items())
        ],
        "top": top,
        "least": least,
        "stock": {
            "count": len(products),
            "cost": float(sum((p.quantity * p.buy_price for p in products), ZERO)),
            "retail": float(sum((p.quantity * p.sell_price for p in products), ZERO)),
            "low": len(low),
            "out": len(out),
        },
        "debts": {"receivable": float(receivable), "payable": float(payable),
                  "overdue_count": overdue_count, "overdue": float(overdue_sum)},
        "attention": [{"name": p.name, "unit": p.unit, "quantity": float(p.quantity)} for p in attention],
    }



def summary_text(s):
    lines = [
        f"📊 Kunlik hisobot ({s['date']})",
        "",
        f"💰 Bugungi savdo: {money(s['today']['revenue'])} so'm",
        f"📈 Bugungi foyda: {money(s['today']['profit'])} so'm",
        "",
        f"🏬 Ombor qiymati: {money(s['stock']['cost'])} so'm",
        f"👥 Mijozlar qarzi: {money(s['debts']['receivable'])} so'm",
        f"🚚 Yetkazib beruvchilarga qarzimiz: {money(s['debts']['payable'])} so'm",
    ]
    if s["debts"].get("overdue_count"):
        lines.append(f"⏰ Muddati o'tgan qarzlar: {s['debts']['overdue_count']} ta ({money(s['debts']['overdue'])} so'm)")
    if s["top"]:
        lines += ["", f"🔥 Eng ko'p sotilgan ({s['days']} kun):"]
        lines += [f"• {r['name']}: {r['qty']:g} {r['unit']}" for r in s["top"][:3]]
    if s["attention"]:
        lines += ["", "⚠️ Tugayotgan tovarlar:"]
        lines += [f"• {r['name']}: {r['quantity']:g} {r['unit']}" for r in s["attention"]]
    return "\n".join(lines)
