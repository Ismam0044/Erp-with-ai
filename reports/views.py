from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.db.models import F, Q, Sum
from django.shortcuts import render
from django.utils import timezone

from accounts.models import CashBookEntry
from core.export import xlsx_response
from core.permissions import area_required
from core.utils import accessible_warehouses, date_param, resolve_warehouse
from inventory.models import Stock, StockAdjustment
from parties.models import Party
from sales.models import SalesInvoice, SalesInvoiceItem, SalesReturn, SalesReturnItem
from sales.services import SALES_RETURN_CATEGORY

ZERO = Decimal("0")

# Cash-book categories the system writes itself. They move money between cash
# and stock/parties, so they aren't operating expenses in the profit report.
SYSTEM_CASH_CATEGORIES = {"Sales", "Purchase", "Payment", "Receipt", SALES_RETURN_CATEGORY}


@area_required("reports")
def index(request):
    return render(request, "reports/index.html")


@area_required("reports")
def low_stock(request):
    warehouses = accessible_warehouses(request.user)
    warehouse_id = request.GET.get("warehouse_id")

    stocks = Stock.objects.select_related("item", "warehouse", "item__unit").filter(
        quantity__lte=F("item__reorder_level"), warehouse__in=warehouses, item__is_active=True
    ).order_by("quantity")
    selected = resolve_warehouse(warehouses, warehouse_id)
    if selected:
        stocks = stocks.filter(warehouse=selected)
    low_items = list(stocks)

    if request.GET.get("export") == "xlsx":
        return xlsx_response(
            "low-stock", "Low stock",
            ["Item", "Code", "Warehouse", "In stock", "Unit", "Reorder level", "Cost price"],
            [[s.item.name, s.item.code or "", s.warehouse.name, s.quantity, s.item.unit.short_name,
              s.item.reorder_level, s.item.cost_price] for s in low_items],
            money_columns=[6],
        )

    return render(request, "reports/low_stock.html", {
        "warehouses": warehouses,
        "selected_warehouse_id": warehouse_id,
        "low_items": low_items,
    })


@area_required("reports")
def dues(request):
    parties = Party.objects.filter(is_active=True).with_balance()
    rows = [{"party": p, "balance": p.balance} for p in parties if p.balance != 0]

    receivables = sorted([r for r in rows if r["balance"] > 0], key=lambda r: -r["balance"])
    payables = sorted([r for r in rows if r["balance"] < 0], key=lambda r: r["balance"])
    total_receivable = sum((r["balance"] for r in receivables), ZERO)
    total_payable = sum((-r["balance"] for r in payables), ZERO)

    if request.GET.get("export") == "xlsx":
        return xlsx_response(
            "dues", "Dues",
            ["Party", "Phone", "Type", "They owe us", "We owe them"],
            [[r["party"].name, r["party"].phone, r["party"].get_type_display(), r["balance"], None] for r in receivables]
            + [[r["party"].name, r["party"].phone, r["party"].get_type_display(), None, -r["balance"]] for r in payables],
            money_columns=[3, 4],
            totals=["Total", "", "", total_receivable, total_payable],
        )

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
    the_date = date_param(request, "date", timezone.localdate())

    invoices = SalesInvoice.objects.filter(date=the_date, warehouse__in=warehouses).select_related("warehouse", "party")
    returns = SalesReturn.objects.filter(date=the_date, warehouse__in=warehouses).select_related("invoice", "invoice__party")
    selected = resolve_warehouse(warehouses, warehouse_id)
    if selected:
        invoices = invoices.filter(warehouse=selected)
        returns = returns.filter(warehouse=selected)
    invoices = invoices.order_by("-id")
    returns = list(returns.order_by("-id"))

    totals = invoices.aggregate(total=Sum("total"), paid=Sum("paid_amount"))
    total_sales = totals["total"] or ZERO
    total_paid = totals["paid"] or ZERO
    total_returns = sum((r.total for r in returns), ZERO)

    if request.GET.get("export") == "xlsx":
        rows = [[i.invoice_no, i.party.name if i.party else "Walk-in", i.warehouse.name,
                 i.get_payment_type_display(), i.total, i.paid_amount, i.due_amount] for i in invoices]
        rows += [[r.return_no, (r.invoice.party.name if r.invoice.party else "Walk-in"), r.warehouse.name,
                  f"Return ({r.get_refund_mode_display()})", -r.total, None, None] for r in returns]
        return xlsx_response(
            f"daily-sales-{the_date}", f"Sales {the_date:%d %b %Y}",
            ["Invoice", "Customer", "Warehouse", "Payment", "Total", "Paid", "Due"], rows,
            money_columns=[4, 5, 6],
            totals=["Net sales", "", "", "", total_sales - total_returns, total_paid, total_sales - total_paid],
        )

    return render(request, "reports/daily_sales.html", {
        "warehouses": warehouses,
        "selected_warehouse_id": warehouse_id,
        "the_date": the_date.isoformat(),
        "invoices": invoices,
        "returns": returns,
        "total_sales": total_sales,
        "total_paid": total_paid,
        "total_due": total_sales - total_paid,
        "total_returns": total_returns,
        "net_sales": total_sales - total_returns,
    })


def profit_figures(warehouses, date_from, date_to):
    """Revenue, cost of goods, stock write-offs and expenses for a period.

    Revenue is what customers actually paid for goods (each line's share of its
    invoice's discount is taken off), minus returns. Cost uses the item cost
    recorded at the moment of sale.
    """
    period = Q(date__gte=date_from, date__lte=date_to, warehouse__in=warehouses)

    per_item = defaultdict(lambda: {"name": "", "unit": "", "qty": ZERO, "revenue": ZERO, "cost": ZERO})
    lines = SalesInvoiceItem.objects.filter(
        invoice__date__gte=date_from, invoice__date__lte=date_to, invoice__warehouse__in=warehouses
    ).values("item_id", "item__name", "item__unit__short_name", "quantity", "unit_price", "unit_cost",
             "invoice__total", "invoice__subtotal")
    for ln in lines:
        factor = ln["invoice__total"] / ln["invoice__subtotal"] if ln["invoice__subtotal"] else Decimal("1")
        row = per_item[ln["item_id"]]
        row["name"], row["unit"] = ln["item__name"], ln["item__unit__short_name"]
        row["qty"] += ln["quantity"]
        row["revenue"] += ln["quantity"] * ln["unit_price"] * factor
        row["cost"] += ln["quantity"] * ln["unit_cost"]

    returned = SalesReturnItem.objects.filter(
        sales_return__date__gte=date_from, sales_return__date__lte=date_to, sales_return__warehouse__in=warehouses
    ).values("item_id", "item__name", "item__unit__short_name", "quantity", "unit_price", "unit_cost")
    for ln in returned:
        row = per_item[ln["item_id"]]
        row["name"], row["unit"] = ln["item__name"], ln["item__unit__short_name"]
        row["qty"] -= ln["quantity"]
        row["revenue"] -= ln["quantity"] * ln["unit_price"]
        row["cost"] -= ln["quantity"] * ln["unit_cost"]

    items = []
    for row in per_item.values():
        row["revenue"] = row["revenue"].quantize(Decimal("0.01"))
        row["profit"] = row["revenue"] - row["cost"]
        row["margin"] = (row["profit"] / row["revenue"] * 100) if row["revenue"] else None
        items.append(row)
    items.sort(key=lambda r: -r["profit"])

    revenue = sum((r["revenue"] for r in items), ZERO)
    cogs = sum((r["cost"] for r in items), ZERO)
    gross_sales = SalesInvoice.objects.filter(period).aggregate(t=Sum("total"))["t"] or ZERO
    returns_total = SalesReturn.objects.filter(period).aggregate(t=Sum("total"))["t"] or ZERO

    adjustments = StockAdjustment.objects.filter(period).exclude(reason=StockAdjustment.Reason.OPENING)
    stock_change = sum((a.value_change for a in adjustments.only("quantity_before", "quantity_after", "unit_cost")), ZERO)

    expense_rows = list(
        CashBookEntry.objects.filter(period, entry_type=CashBookEntry.EntryType.OUT)
        .exclude(category__in=SYSTEM_CASH_CATEGORIES)
        .values("category").annotate(total=Sum("amount")).order_by("-total")
    )
    for row in expense_rows:
        row["category"] = row["category"] or "Uncategorised"
    expenses = sum((r["total"] for r in expense_rows), ZERO)

    gross_profit = revenue - cogs
    return {
        "gross_sales": gross_sales,
        "returns_total": returns_total,
        "revenue": revenue,
        "cogs": cogs,
        "gross_profit": gross_profit,
        "gross_margin": (gross_profit / revenue * 100) if revenue else None,
        "stock_change": stock_change,
        "expense_rows": expense_rows,
        "expenses": expenses,
        "net_profit": gross_profit + stock_change - expenses,
        "items": items,
    }


@area_required("reports")
def profit(request):
    warehouses = accessible_warehouses(request.user)
    today = timezone.localdate()
    date_from = date_param(request, "date_from", today.replace(day=1))
    date_to = date_param(request, "date_to", today)
    if date_from > date_to:
        date_from, date_to = date_to, date_from
    selected = resolve_warehouse(warehouses, request.GET.get("warehouse_id"))
    scope = warehouses.filter(pk=selected.pk) if selected else warehouses

    figures = profit_figures(scope, date_from, date_to)

    if request.GET.get("export") == "xlsx":
        f = figures
        summary = [
            ["SUMMARY", None, None, None, None, None],
            ["Sales (after discounts)", None, None, f["gross_sales"], None, None],
            ["Returns", None, None, -f["returns_total"], None, None],
            ["Net revenue", None, None, f["revenue"], None, None],
            ["Cost of goods sold", None, None, -f["cogs"], None, None],
            ["Gross profit", None, None, f["gross_profit"], None, None],
            ["Stock adjustments", None, None, f["stock_change"], None, None],
            *[[f"Expense: {e['category']}", None, None, -e["total"], None, None] for e in f["expense_rows"]],
            ["NET PROFIT", None, None, f["net_profit"], None, None],
            [None] * 6,
            ["BY ITEM", None, None, None, None, None],
        ]
        rows = summary + [
            [r["name"], r["qty"], r["unit"], r["revenue"], r["cost"], r["profit"]] for r in figures["items"]
        ]
        return xlsx_response(
            f"profit-{date_from}-to-{date_to}", f"Profit {date_from:%d %b} - {date_to:%d %b %Y}",
            ["Item / line", "Qty sold", "Unit", "Revenue", "Cost", "Profit"], rows,
            money_columns=[3, 4, 5],
        )

    return render(request, "reports/profit.html", {
        **figures,
        "warehouses": warehouses,
        "selected_warehouse_id": request.GET.get("warehouse_id", ""),
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "presets": [
            ("Today", today, today),
            ("Last 7 days", today - timedelta(days=6), today),
            ("This month", today.replace(day=1), today),
            ("Last month", (today.replace(day=1) - timedelta(days=1)).replace(day=1), today.replace(day=1) - timedelta(days=1)),
        ],
    })
