from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import Count, F, Sum
from django.shortcuts import render
from django.utils import timezone

from inventory.models import Stock
from parties.models import Party
from sales.models import SalesInvoice

from .utils import accessible_warehouses

CHART_DAYS = 14


def _nice_ceiling(value):
    """Round up to a clean axis maximum (1, 2, 2.5, 5 x 10^n)."""
    if value <= 0:
        return Decimal("1000")
    exponent = len(str(int(value))) - 1
    magnitude = Decimal(10) ** exponent
    for step in (1, 2, Decimal("2.5"), 5, 10):
        if value <= step * magnitude:
            return step * magnitude
    return 10 * magnitude


def _sales_series(invoices, today):
    start = today - timedelta(days=CHART_DAYS - 1)
    totals = {
        row["date"]: row["total"]
        for row in invoices.filter(date__gte=start).values("date").annotate(total=Sum("total"))
    }
    days = [start + timedelta(days=i) for i in range(CHART_DAYS)]
    values = [totals.get(d) or Decimal("0") for d in days]
    axis_max = _nice_ceiling(max(values))
    bars = [
        {
            "date": d,
            "total": v,
            "pct": float(v / axis_max * 100) if axis_max else 0,
            "is_today": d == today,
            "show_label": i % 2 == (CHART_DAYS - 1) % 2,  # every other day, always incl. today
        }
        for i, (d, v) in enumerate(zip(days, values))
    ]
    return {
        "bars": bars,
        "axis_max": axis_max,
        "axis_mid": axis_max / 2,
        "period_total": sum(values, Decimal("0")),
    }


@login_required
def dashboard(request):
    today = timezone.localdate()
    warehouses = accessible_warehouses(request.user)
    invoices = SalesInvoice.objects.filter(warehouse__in=warehouses)

    today_stats = invoices.filter(date=today).aggregate(total=Sum("total"), count=Count("id"))
    todays_sales = today_stats["total"] or Decimal("0")
    yesterdays_sales = invoices.filter(date=today - timedelta(days=1)).aggregate(t=Sum("total"))["t"] or Decimal("0")
    sales_change = (
        round((todays_sales - yesterdays_sales) / yesterdays_sales * 100) if yesterdays_sales else None
    )

    low_stock = Stock.objects.filter(
        warehouse__in=warehouses, quantity__lte=F("item__reorder_level")
    ).select_related("item", "item__unit", "warehouse").order_by("quantity")

    balances = [p.balance for p in Party.objects.filter(is_active=True).with_balance() if p.balance > 0]

    context = {
        "todays_sales": todays_sales,
        "todays_invoice_count": today_stats["count"],
        "sales_change": sales_change,
        "low_stock_count": low_stock.count(),
        "low_stock_items": low_stock[:5],
        "total_receivable": sum(balances, Decimal("0")),
        "dues_party_count": len(balances),
        "chart": _sales_series(invoices, today),
        "recent_sales": invoices.select_related("party", "warehouse").order_by("-created_at")[:6],
    }
    return render(request, "dashboard.html", context)
