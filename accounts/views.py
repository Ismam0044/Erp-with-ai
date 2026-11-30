from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from core.permissions import area_required
from django.db.models import Q, Sum
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.export import xlsx_response
from core.utils import accessible_warehouses, date_param, resolve_warehouse

from .models import CashBookEntry



@area_required("accounts")
def cash_book(request):
    warehouses = accessible_warehouses(request.user)
    warehouse_id = request.GET.get("warehouse_id")
    today = timezone.localdate()
    date_from = date_param(request, "date_from", today - timedelta(days=30)).isoformat()
    date_to = date_param(request, "date_to", today).isoformat()

    entries = CashBookEntry.objects.filter(
        date__gte=date_from, date__lte=date_to, warehouse__in=warehouses
    ).select_related("warehouse", "created_by")
    selected = resolve_warehouse(warehouses, warehouse_id)
    if selected:
        entries = entries.filter(warehouse=selected)
    entries = entries.order_by("-date", "-id")

    totals = entries.aggregate(
        cash_in=Sum("amount", filter=Q(entry_type=CashBookEntry.EntryType.IN)),
        cash_out=Sum("amount", filter=Q(entry_type=CashBookEntry.EntryType.OUT)),
    )
    cash_in = totals["cash_in"] or Decimal("0")
    cash_out = totals["cash_out"] or Decimal("0")

    if request.GET.get("export") == "xlsx":
        return xlsx_response(
            f"cash-book-{date_from}-to-{date_to}", "Cash book",
            ["Date", "Category", "Details", "Reference", "Warehouse", "Cash in", "Cash out", "By"],
            [[e.date, e.category, e.description, e.reference, e.warehouse.name,
              e.amount if e.entry_type == CashBookEntry.EntryType.IN else None,
              e.amount if e.entry_type == CashBookEntry.EntryType.OUT else None,
              e.created_by.username] for e in entries],
            money_columns=[5, 6],
            totals=["Total", "", "", "", "", cash_in, cash_out, f"Net {cash_in - cash_out:,.2f}"],
        )

    context = {
        "warehouses": warehouses,
        "entries": entries,
        "selected_warehouse_id": warehouse_id,
        "date_from": date_from,
        "date_to": date_to,
        "cash_in": cash_in,
        "cash_out": cash_out,
        "net_cash": cash_in - cash_out,
    }
    return render(request, "accounts/cash_book.html", context)


@area_required("accounts")
@require_POST
def add_cash_entry(request):
    warehouses = accessible_warehouses(request.user)
    warehouse = resolve_warehouse(warehouses, request.POST.get("warehouse_id"))
    try:
        amount = Decimal(request.POST.get("amount") or "0")
    except InvalidOperation:
        amount = Decimal("0")

    if not warehouse or amount <= 0:
        messages.error(request, "Select a warehouse and enter a valid amount.")
        return redirect("accounts:cash_book")

    CashBookEntry.objects.create(
        warehouse=warehouse,
        date=request.POST.get("date") or timezone.localdate(),
        entry_type=request.POST.get("entry_type", CashBookEntry.EntryType.OUT),
        amount=amount,
        category=request.POST.get("category", ""),
        description=request.POST.get("description", ""),
        created_by=request.user,
    )
    messages.success(request, "Cash book entry recorded.")
    return redirect("accounts:cash_book")
