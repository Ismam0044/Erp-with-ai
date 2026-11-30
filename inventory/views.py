from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.cart import SessionCart
from core.export import xlsx_response
from core.models import Warehouse
from core.permissions import area_required, check_warehouse_access
from core.utils import (
    accessible_warehouses,
    fmt_qty,
    item_by_code,
    resolve_warehouse,
    scan_not_found,
    scanned_trigger,
)

from .forms import ItemForm, StockAdjustmentForm
from .models import Item, ItemGroup, Stock, StockAdjustment
from .services import InsufficientStockError, adjust_stock, complete_transfer

CART_SESSION_KEY = "transfer_cart"


def _cart_context(request):
    cart = SessionCart(request, CART_SESSION_KEY)
    return {"cart_lines": list(cart)}


@area_required("inventory")
def transfer_entry(request):
    source_warehouses = accessible_warehouses(request.user)
    from_warehouse = resolve_warehouse(source_warehouses, request.session.get("transfer_from_id")) or source_warehouses.first()
    context = {
        "source_warehouses": source_warehouses,
        "warehouses": Warehouse.objects.filter(is_active=True),
        "from_warehouse": from_warehouse,
        **_cart_context(request),
    }
    return render(request, "inventory/transfer.html", context)


@area_required("inventory")
def set_from_warehouse(request):
    warehouse = resolve_warehouse(accessible_warehouses(request.user), request.GET.get("from_warehouse_id"))
    if warehouse:
        request.session["transfer_from_id"] = warehouse.id
    return item_search(request)


@area_required("inventory")
def item_search(request):
    source_warehouses = accessible_warehouses(request.user)
    from_warehouse = resolve_warehouse(source_warehouses, request.session.get("transfer_from_id")) or source_warehouses.first()
    q = request.GET.get("q", "").strip()
    items = Item.objects.filter(is_active=True)
    if q:
        items = items.filter(name__icontains=q) | items.filter(code__icontains=q)
    items = items.select_related("unit")[:30]

    stock_by_item = {}
    if from_warehouse:
        stock_by_item = {s.item_id: s.quantity for s in Stock.objects.filter(warehouse=from_warehouse, item__in=items)}

    tiles = [{"item": item, "stock": stock_by_item.get(item.id, 0)} for item in items]
    return render(request, "inventory/_item_grid.html", {"tiles": tiles})


@area_required("inventory")
@require_POST
def add_to_cart(request):
    item = get_object_or_404(Item, pk=request.POST.get("item_id"), is_active=True)
    cart = SessionCart(request, CART_SESSION_KEY)
    cart.add(item, quantity=1, unit_price=Decimal("0"))
    return render(request, "inventory/_cart_items.html", _cart_context(request))


@area_required("inventory")
@require_POST
def scan_add(request):
    code = request.POST.get("code", "")
    item = item_by_code(code)
    if not item:
        return scan_not_found(code)
    SessionCart(request, CART_SESSION_KEY).add(item, quantity=1, unit_price=Decimal("0"))
    return scanned_trigger(render(request, "inventory/_cart_items.html", _cart_context(request)), item)


@area_required("inventory")
@require_POST
def update_cart_line(request):
    cart = SessionCart(request, CART_SESSION_KEY)
    try:
        quantity = Decimal(request.POST.get("quantity", "0"))
    except InvalidOperation:
        quantity = Decimal("0")
    cart.set_quantity(request.POST.get("item_id"), quantity)
    return render(request, "inventory/_cart_items.html", _cart_context(request))


@area_required("inventory")
@require_POST
def remove_cart_line(request):
    cart = SessionCart(request, CART_SESSION_KEY)
    cart.remove(request.POST.get("item_id"))
    return render(request, "inventory/_cart_items.html", _cart_context(request))


@area_required("inventory")
@require_POST
def checkout(request):
    from_warehouse = resolve_warehouse(accessible_warehouses(request.user), request.POST.get("from_warehouse_id"))
    to_warehouse = resolve_warehouse(Warehouse.objects.filter(is_active=True), request.POST.get("to_warehouse_id"))
    cart = SessionCart(request, CART_SESSION_KEY)

    if not from_warehouse or not to_warehouse:
        messages.error(request, "Select both a source and destination warehouse.")
        return redirect("inventory:transfer_entry")

    lines = [{"item": Item.objects.get(pk=l["item_id"]), "quantity": l["quantity"]} for l in cart]

    try:
        transfer = complete_transfer(
            from_warehouse=from_warehouse, to_warehouse=to_warehouse, date=timezone.localdate(),
            lines=lines, user=request.user, note=request.POST.get("note", ""),
        )
    except (InsufficientStockError, ValueError) as exc:
        messages.error(request, str(exc))
        return redirect("inventory:transfer_entry")

    cart.clear()
    messages.success(request, f"Transfer #{transfer.pk} completed: {from_warehouse.name} -> {to_warehouse.name}")
    return redirect("inventory:transfer_entry")


# ---------------------------------------------------------------- items

@area_required("inventory")
def item_list(request):
    warehouses = accessible_warehouses(request.user)
    q = request.GET.get("q", "").strip()
    group_id = request.GET.get("group", "")
    status = request.GET.get("status", "active")

    zero = Value(0, output_field=DecimalField(max_digits=12, decimal_places=2))
    items = Item.objects.select_related("group", "unit").annotate(
        on_hand=Coalesce(Sum("stock_levels__quantity", filter=Q(stock_levels__warehouse__in=warehouses)), zero)
    ).order_by("name")
    if q:
        items = items.filter(Q(name__icontains=q) | Q(code__icontains=q))
    if group_id.isdigit():
        items = items.filter(group_id=group_id)
    if status == "active":
        items = items.filter(is_active=True)
    elif status == "inactive":
        items = items.filter(is_active=False)

    if request.GET.get("export") == "xlsx":
        return xlsx_response(
            "items", "Items",
            ["Name", "Code", "Group", "Unit", "Cost price", "Sale price", "Margin %", "On hand", "Reorder at", "Active"],
            [[i.name, i.code or "", i.group.name, i.unit.short_name, i.cost_price, i.sale_price,
              round((i.sale_price - i.cost_price) / i.sale_price * 100, 1) if i.sale_price else None,
              i.on_hand, i.reorder_level, "Yes" if i.is_active else "No"] for i in items],
            money_columns=[4, 5],
        )

    page = Paginator(items, 50).get_page(request.GET.get("page"))
    for item in page:
        item.margin_pct = (item.sale_price - item.cost_price) / item.sale_price * 100 if item.sale_price else None
    return render(request, "inventory/item_list.html", {
        "page": page,
        "groups": ItemGroup.objects.order_by("name"),
        "q": q, "group_id": group_id, "status": status,
    })


def _item_form_page(request, form, item=None):
    return render(request, "inventory/item_form.html", {
        "form": form, "item": item,
        "warehouses": accessible_warehouses(request.user),
        "stock_rows": (
            Stock.objects.filter(item=item, warehouse__in=accessible_warehouses(request.user)).select_related("warehouse")
            if item else []
        ),
    })


@area_required("inventory")
def item_create(request):
    form = ItemForm(request.POST or None, initial={"is_active": True})
    if request.method == "POST" and form.is_valid():
        opening = form.cleaned_data.get("opening_stock") or Decimal("0")
        warehouse = resolve_warehouse(accessible_warehouses(request.user), request.POST.get("opening_warehouse"))
        with transaction.atomic():
            item = form.save()
            if opening > 0 and warehouse:
                adjust_stock(warehouse=warehouse, item=item, new_quantity=opening,
                             reason=StockAdjustment.Reason.OPENING, user=request.user)
        messages.success(request, f"Item “{item.name}” added.")
        if getattr(form, "loss_warning", False):
            messages.warning(request, "Heads up: its sale price is below its cost price.")
        if "add_another" in request.POST:
            return redirect("inventory:item_create")
        return redirect("inventory:item_list")
    return _item_form_page(request, form)


@area_required("inventory")
def item_edit(request, pk):
    item = get_object_or_404(Item, pk=pk)
    form = ItemForm(request.POST or None, instance=item)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Item “{item.name}” saved.")
        if getattr(form, "loss_warning", False):
            messages.warning(request, "Heads up: its sale price is below its cost price.")
        return redirect("inventory:item_list")
    return _item_form_page(request, form, item)


@area_required("inventory")
def item_import(request):
    from .importing import COLUMNS, EXAMPLE_ROWS, ImportProblem, import_items, read_rows

    warehouses = accessible_warehouses(request.user)
    if request.GET.get("template"):
        return xlsx_response("items-import-template", "Items", COLUMNS, EXAMPLE_ROWS, money_columns=[4, 5])

    errors = []
    if request.method == "POST":
        upload = request.FILES.get("file")
        warehouse = resolve_warehouse(warehouses, request.POST.get("warehouse"))
        if not upload:
            errors = ["Choose the Excel file to import."]
        elif upload.size > 5 * 1024 * 1024:
            errors = ["That file is over 5 MB. Split it into smaller files."]
        else:
            try:
                rows = read_rows(upload)
                created, updated = import_items(rows, warehouse=warehouse, user=request.user)
            except ImportProblem as exc:
                errors = exc.errors
            else:
                messages.success(request, f"Import done: {created} new item{'s' if created != 1 else ''}, {updated} updated.")
                return redirect("inventory:item_list")
    return render(request, "inventory/item_import.html", {"warehouses": warehouses, "errors": errors})


# ---------------------------------------------------------------- stock adjustments

@area_required("inventory")
def adjustments(request):
    warehouses = accessible_warehouses(request.user)
    initial = {}
    if request.GET.get("item", "").isdigit():
        initial["item"] = request.GET["item"]
    form = StockAdjustmentForm(request.POST or None, warehouses=warehouses, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        check_warehouse_access(request.user, data["warehouse"])
        try:
            adj = adjust_stock(
                warehouse=data["warehouse"], item=data["item"], new_quantity=data["counted_quantity"],
                reason=data["reason"], note=data["note"], user=request.user,
            )
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            sign = "+" if adj.change > 0 else "−"
            messages.success(request, (
                f"{adj.item.name} at {adj.warehouse.name}: {fmt_qty(adj.quantity_before)} → "
                f"{fmt_qty(adj.quantity_after)} ({sign}{fmt_qty(abs(adj.change))})."
            ))
            return redirect("inventory:adjustments")

    history = StockAdjustment.objects.filter(warehouse__in=warehouses).select_related(
        "item", "item__unit", "warehouse", "created_by"
    ).order_by("-id")
    if request.GET.get("export") == "xlsx":
        return xlsx_response(
            "stock-adjustments", "Stock adjustments",
            ["Date", "Item", "Warehouse", "Before", "After", "Change", "Value change", "Reason", "Note", "By"],
            [[a.date, a.item.name, a.warehouse.name, a.quantity_before, a.quantity_after, a.change,
              a.value_change, a.get_reason_display(), a.note, a.created_by.username] for a in history],
            money_columns=[6],
        )
    return render(request, "inventory/adjustments.html", {
        "form": form,
        "page": Paginator(history, 30).get_page(request.GET.get("page")),
    })


@area_required("inventory")
def stock_level(request):
    """htmx: current quantity of the chosen item in the chosen warehouse."""
    warehouse = resolve_warehouse(accessible_warehouses(request.user), request.GET.get("warehouse"))
    item_id = request.GET.get("item", "")
    qty = None
    if warehouse and item_id.isdigit():
        qty = Stock.objects.filter(warehouse=warehouse, item_id=item_id).values_list("quantity", flat=True).first() or 0
    return render(request, "inventory/_stock_level.html", {"qty": qty})
