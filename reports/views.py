from core.permissions import area_required
from django.db.models import F, Sum
from django.shortcuts import render
from django.utils import timezone

from core.utils import accessible_warehouses, date_param, resolve_warehouse
from inventory.models import Stock
from parties.models import Party
from sales.models import SalesInvoice


@area_required("reports")
def index(request):
    return render(request, "reports/index.html")


@area_required("reports")
def low_stock(request):
    warehouses = accessible_warehouses(request.user)
    warehouse_id = request.GET.get("warehouse_id")

    stocks = Stock.objects.select_related("item", "warehouse", "item__unit").filter(
        quantity__lte=F("item__reorder_level"), warehouse__in=warehouses
    ).order_by("quantity")
    selected = resolve_warehouse(warehouses, warehouse_id)
    if selected:
        stocks = stocks.filter(warehouse=selected)

    low_items = list(stocks)

    return render(request, "reports/low_stock.html", {
        "warehouses": warehouses,
        "selected_warehouse_id": warehouse_id,
        "low_items": low_items,
    })


@area_required("reports")
def dues(request):
    parties = Party.objects.filter(is_active=True).with_balance()
    rows = [{"party": p, "balance": p.balance} for p in parties]
    rows = [r for r in rows if r["balance"] != 0]

    receivables = sorted([r for r in rows if r["balance"] > 0], key=lambda r: -r["balance"])
    payables = sorted([r for r in rows if r["balance"] < 0], key=lambda r: r["balance"])

    total_receivable = sum((r["balance"] for r in receivables), 0)
    total_payable = sum((-r["balance"] for r in payables), 0)

    return render(request, "reports/dues.html", {
        "receivables": receivables,
        "payables": payables,
        "total_receivable": total_receivable,
        "total_payable": total_payable,
    })


@area_required("reports")
def daily_sales(request):
    warehouses = accessible_warehouses(request.user)
    warehouse_id = request.GET.get("warehouse_id")
    the_date = date_param(request, "date", timezone.localdate()).isoformat()

    invoices = SalesInvoice.objects.filter(date=the_date, warehouse__in=warehouses).select_related("warehouse", "party")
    selected = resolve_warehouse(warehouses, warehouse_id)
    if selected:
        invoices = invoices.filter(warehouse=selected)
    invoices = invoices.order_by("-id")

    totals = invoices.aggregate(total=Sum("total"), paid=Sum("paid_amount"))
    total_sales = totals["total"] or 0
    total_paid = totals["paid"] or 0

    return render(request, "reports/daily_sales.html", {
        "warehouses": warehouses,
        "selected_warehouse_id": warehouse_id,
        "the_date": the_date,
        "invoices": invoices,
        "total_sales": total_sales,
        "total_paid": total_paid,
        "total_due": total_sales - total_paid,
    })
