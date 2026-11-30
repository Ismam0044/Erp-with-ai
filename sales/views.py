from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.cart import SessionCart
from core.export import xlsx_response
from core.permissions import area_required, check_warehouse_access, user_can
from core.utils import (
    accessible_warehouses,
    date_param,
    item_by_code,
    resolve_warehouse,
    scan_not_found,
    scanned_trigger,
)
from inventory.models import Item, Stock
from parties.models import Party

from .models import SalesInvoice, SalesReturn
from .services import (
    InsufficientStockError,
    complete_return,
    complete_sale,
    returnable_lines,
)

CART_SESSION_KEY = "sales_cart"


def _current_warehouse(request):
    warehouses = accessible_warehouses(request.user)
    warehouse_id = request.session.get("pos_warehouse_id")
    warehouse = resolve_warehouse(warehouses, warehouse_id)
    return warehouse or warehouses.first()


def _cart_context(request, warehouse):
    cart = SessionCart(request, CART_SESSION_KEY)
    lines = list(cart)
    subtotal = cart.subtotal
    return {"cart_lines": lines, "cart_subtotal": subtotal, "warehouse": warehouse}


@area_required("sales")
def pos(request):
    warehouses = accessible_warehouses(request.user)
    warehouse = _current_warehouse(request)
    if warehouse:
        request.session["pos_warehouse_id"] = warehouse.id

    context = {
        "warehouses": warehouses,
        "parties": Party.objects.filter(is_active=True, type__in=[Party.Type.CUSTOMER, Party.Type.BOTH]).order_by("name"),
        "payment_types": SalesInvoice.PaymentType.choices,
        **_cart_context(request, warehouse),
    }
    return render(request, "sales/pos.html", context)


@area_required("sales")
def set_warehouse(request):
    warehouse_id = request.GET.get("warehouse_id") or request.POST.get("warehouse_id")
    warehouses = accessible_warehouses(request.user)
    warehouse = resolve_warehouse(warehouses, warehouse_id)
    if warehouse:
        request.session["pos_warehouse_id"] = warehouse.id
    return item_search(request)


@area_required("sales")
def item_search(request):
    warehouse = _current_warehouse(request)
    q = request.GET.get("q", "").strip()
    items = Item.objects.filter(is_active=True)
    if q:
        items = items.filter(name__icontains=q) | items.filter(code__icontains=q)
    items = items.select_related("unit")[:30]

    stock_by_item = {}
    if warehouse:
        stock_by_item = {
            s.item_id: s.quantity
            for s in Stock.objects.filter(warehouse=warehouse, item__in=items)
        }

    tiles = [
        {"item": item, "stock": stock_by_item.get(item.id, 0)}
        for item in items
    ]
    return render(request, "sales/_item_grid.html", {"tiles": tiles, "warehouse": warehouse})


@area_required("sales")
@require_POST
def add_to_cart(request):
    warehouse = _current_warehouse(request)
    item = get_object_or_404(Item, pk=request.POST.get("item_id"), is_active=True)
    cart = SessionCart(request, CART_SESSION_KEY)
    cart.add(item, quantity=1, unit_price=item.sale_price)
    return render(request, "sales/_cart_update.html", _cart_context(request, warehouse))


@area_required("sales")
@require_POST
def scan_add(request):
    """Barcode scanner (or Enter in the search box): add the item with that exact code."""
    code = request.POST.get("code", "")
    item = item_by_code(code)
    if not item:
        return scan_not_found(code)
    SessionCart(request, CART_SESSION_KEY).add(item, quantity=1, unit_price=item.sale_price)
    response = render(request, "sales/_cart_update.html", _cart_context(request, _current_warehouse(request)))
    return scanned_trigger(response, item)


@area_required("sales")
@require_POST
def update_cart_line(request):
    warehouse = _current_warehouse(request)
    cart = SessionCart(request, CART_SESSION_KEY)
    try:
        quantity = Decimal(request.POST.get("quantity", "0"))
    except InvalidOperation:
        quantity = Decimal("0")
    cart.set_quantity(request.POST.get("item_id"), quantity)
    return render(request, "sales/_cart_update.html", _cart_context(request, warehouse))


@area_required("sales")
@require_POST
def remove_cart_line(request):
    warehouse = _current_warehouse(request)
    cart = SessionCart(request, CART_SESSION_KEY)
    cart.remove(request.POST.get("item_id"))
    return render(request, "sales/_cart_update.html", _cart_context(request, warehouse))


@area_required("sales")
@require_POST
def checkout(request):
    warehouse = _current_warehouse(request)
    cart = SessionCart(request, CART_SESSION_KEY)
    party_id = request.POST.get("party_id")
    party = Party.objects.filter(pk=party_id).first() if party_id else None

    try:
        discount = Decimal(request.POST.get("discount") or "0")
        paid_amount = Decimal(request.POST.get("paid_amount") or "0")
    except InvalidOperation:
        messages.error(request, "Invalid amount entered.")
        return redirect("sales:pos")

    if not warehouse:
        messages.error(request, "No warehouse available for this user.")
        return redirect("sales:pos")

    try:
        invoice = complete_sale(
            warehouse=warehouse,
            party=party,
            payment_type=request.POST.get("payment_type", SalesInvoice.PaymentType.CASH),
            paid_amount=paid_amount,
            discount=discount,
            cart=cart,
            user=request.user,
        )
    except InsufficientStockError as exc:
        messages.error(request, str(exc))
        return redirect("sales:pos")
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("sales:pos")

    messages.success(request, f"Sale completed: {invoice.invoice_no}")
    return redirect("sales:receipt", pk=invoice.pk)


@area_required("sales")
def receipt(request, pk):
    invoice = get_object_or_404(SalesInvoice.objects.select_related("party", "warehouse", "created_by"), pk=pk)
    check_warehouse_access(request.user, invoice.warehouse)
    returns = list(invoice.returns.select_related("created_by").prefetch_related("items__item").order_by("id"))
    return render(request, "sales/receipt.html", {
        "invoice": invoice,
        "items": invoice.items.select_related("item", "item__unit"),
        "returns": returns,
        "returned_total": sum((r.total for r in returns), Decimal("0")),
        "can_return": user_can(request.user, "returns") and invoice.status != SalesInvoice.Status.CANCELLED,
    })


@area_required("sales")
def invoice_list(request):
    """Find past sales by number, customer or date (to reprint or take a return)."""
    warehouses = accessible_warehouses(request.user)
    today = timezone.localdate()
    date_from = date_param(request, "date_from", today - timedelta(days=30))
    date_to = date_param(request, "date_to", today)
    q = request.GET.get("q", "").strip()

    invoices = SalesInvoice.objects.filter(
        warehouse__in=warehouses, date__gte=date_from, date__lte=date_to
    ).select_related("party", "warehouse").order_by("-id")
    selected = resolve_warehouse(warehouses, request.GET.get("warehouse_id"))
    if selected:
        invoices = invoices.filter(warehouse=selected)
    if q:
        invoices = invoices.filter(
            Q(invoice_no__icontains=q) | Q(party__name__icontains=q) | Q(party__phone__icontains=q)
        )

    if request.GET.get("export") == "xlsx":
        return xlsx_response(
            f"sales-{date_from}-to-{date_to}", "Sales invoices",
            ["Invoice", "Date", "Customer", "Warehouse", "Payment", "Status", "Total", "Paid", "Due"],
            [[i.invoice_no, i.date, i.party.name if i.party else "Walk-in", i.warehouse.name,
              i.get_payment_type_display(), i.get_status_display(), i.total, i.paid_amount, i.due_amount]
             for i in invoices],
            money_columns=[6, 7, 8],
        )

    page = Paginator(invoices, 50).get_page(request.GET.get("page"))
    return render(request, "sales/invoice_list.html", {
        "page": page,
        "warehouses": warehouses,
        "selected_warehouse_id": request.GET.get("warehouse_id", ""),
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "q": q,
    })


@area_required("returns")
def return_create(request, pk):
    invoice = get_object_or_404(SalesInvoice.objects.select_related("party", "warehouse"), pk=pk)
    check_warehouse_access(request.user, invoice.warehouse)
    if invoice.status == SalesInvoice.Status.CANCELLED:
        messages.info(request, "Everything on this invoice has already been returned.")
        return redirect("sales:receipt", pk=invoice.pk)

    if request.method == "POST":
        quantities = {}
        try:
            for key, value in request.POST.items():
                if key.startswith("qty_") and value.strip():
                    quantities[int(key[4:])] = Decimal(value)
        except (ValueError, InvalidOperation):
            messages.error(request, "Enter valid quantities.")
            return redirect("sales:return_create", pk=invoice.pk)
        try:
            sales_return = complete_return(
                invoice=invoice,
                quantities=quantities,
                refund_mode=request.POST.get("refund_mode", SalesReturn.RefundMode.CASH),
                reason=request.POST.get("reason", "").strip(),
                user=request.user,
            )
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect("sales:return_create", pk=invoice.pk)
        if sales_return.refund_mode == SalesReturn.RefundMode.KHATA:
            how = "taken off the customer's due"
        else:
            how = "to refund"
        messages.success(request, f"Return {sales_return.return_no} saved: ৳{sales_return.total:,.2f} {how}.")
        return redirect("sales:receipt", pk=invoice.pk)

    return render(request, "sales/return_form.html", {
        "invoice": invoice,
        "lines": returnable_lines(invoice),
        "refund_modes": SalesReturn.RefundMode.choices,
        "factor": (invoice.total / invoice.subtotal) if invoice.subtotal else Decimal("1"),
    })
