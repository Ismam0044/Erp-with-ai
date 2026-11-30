from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, F, Sum
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from inventory.models import Item, Stock
from parties.models import Party
from sales.models import SalesInvoice, SalesReturn

from .forms import StoreProfileForm
from .models import StoreProfile
from .permissions import area_required, user_can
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


def _daily_totals(queryset, start):
    return {
        row["date"]: row["total"] or Decimal("0")
        for row in queryset.filter(date__gte=start).values("date").annotate(total=Sum("total"))
    }


def _sales_series(invoices, returns, today):
    """Net sales (sales minus returns) per day for the chart."""
    start = today - timedelta(days=CHART_DAYS - 1)
    sold = _daily_totals(invoices, start)
    returned = _daily_totals(returns, start)
    days = [start + timedelta(days=i) for i in range(CHART_DAYS)]
    values = [max(sold.get(d, Decimal("0")) - returned.get(d, Decimal("0")), Decimal("0")) for d in days]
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


def _setup_steps(user, invoices):
    """First-run checklist for whoever sets the shop up; None once it's all done."""
    if not (user_can(user, "inventory") or user_can(user, "parties")):
        return None
    steps = [
        {"title": "Set up your store", "text": "Name, address and phone for your receipts.",
         "done": StoreProfile.load().name != "My Store",
         "url": reverse("store_settings") if user_can(user, "settings") else None},
        {"title": "Add your items", "text": "Type them in, or import your list from Excel.",
         "done": Item.objects.exists(), "url": reverse("inventory:item_import") if user_can(user, "inventory") else None},
        {"title": "Add customers & suppliers", "text": "So you can sell on credit and track dues.",
         "done": Party.objects.exists(), "url": reverse("parties:list") if user_can(user, "parties") else None},
        {"title": "Make your first sale", "text": "Search or scan items in the POS, then press F9.",
         "done": invoices.exists(), "url": reverse("sales:pos") if user_can(user, "sales") else None},
    ]
    if all(s["done"] for s in steps):
        return None
    return {"steps": steps, "done_count": sum(s["done"] for s in steps)}


@login_required
def dashboard(request):
    today = timezone.localdate()
    warehouses = accessible_warehouses(request.user)
    invoices = SalesInvoice.objects.filter(warehouse__in=warehouses)
    returns = SalesReturn.objects.filter(warehouse__in=warehouses)

    def net_sales(day):
        sold = invoices.filter(date=day).aggregate(t=Sum("total"))["t"] or Decimal("0")
        back = returns.filter(date=day).aggregate(t=Sum("total"))["t"] or Decimal("0")
        return sold - back

    today_stats = invoices.filter(date=today).aggregate(count=Count("id"))
    todays_sales = net_sales(today)
    yesterdays_sales = net_sales(today - timedelta(days=1))
    sales_change = (
        round((todays_sales - yesterdays_sales) / yesterdays_sales * 100) if yesterdays_sales else None
    )

    low_stock = Stock.objects.filter(
        warehouse__in=warehouses, quantity__lte=F("item__reorder_level")
    ).select_related("item", "item__unit", "warehouse").order_by("quantity")

    balances = [p.balance for p in Party.objects.filter(is_active=True).with_balance() if p.balance > 0]

    context = {
        "setup": _setup_steps(request.user, invoices),
        "todays_sales": todays_sales,
        "todays_invoice_count": today_stats["count"],
        "sales_change": sales_change,
        "low_stock_count": low_stock.count(),
        "low_stock_items": low_stock[:5],
        "total_receivable": sum(balances, Decimal("0")),
        "dues_party_count": len(balances),
        "chart": _sales_series(invoices, returns, today),
        "recent_sales": invoices.select_related("party", "warehouse").order_by("-created_at")[:6],
    }
    return render(request, "dashboard.html", context)


@area_required("settings")
def store_settings(request):
    form = StoreProfileForm(request.POST or None, instance=StoreProfile.load())
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Store details saved. They now appear on every receipt.")
        return redirect("store_settings")
    return render(request, "store_settings.html", {"form": form})
