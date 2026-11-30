from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from accounts.models import CashBookEntry
from core.numbering import create_with_invoice_no
from core.utils import fmt_qty
from inventory.models import Item, Stock
from parties.models import LedgerEntry

from .models import SalesInvoice, SalesInvoiceItem, SalesReturn, SalesReturnItem


class InsufficientStockError(Exception):
    pass


@transaction.atomic
def complete_sale(*, warehouse, party, payment_type, paid_amount, discount, cart, user):
    if len(cart) == 0:
        raise ValueError("Cart is empty.")
    if payment_type not in SalesInvoice.PaymentType.values:
        raise ValueError("Invalid payment type.")

    subtotal = cart.subtotal
    if discount < 0 or discount > subtotal:
        raise ValueError("Discount must be between 0 and the subtotal.")
    if paid_amount < 0:
        raise ValueError("Paid amount can't be negative.")
    total = subtotal - discount

    # Any difference between total and paid is recorded on the customer's
    # ledger. A walk-in sale has no ledger, so it must be settled exactly -
    # otherwise the unpaid (or overpaid) amount would vanish from the books.
    if party is None and paid_amount != total:
        if paid_amount < total:
            raise ValueError(
                f"Walk-in sale isn't fully paid (total ৳{total}, paid ৳{paid_amount}). "
                "Select a customer to sell on credit."
            )
        raise ValueError(
            f"Paid ৳{paid_amount} is more than the total ৳{total}. "
            "Enter the amount kept, not the cash handed over."
        )

    invoice = create_with_invoice_no(
        SalesInvoice, "SI", warehouse,
        party=party,
        date=timezone.localdate(),
        payment_type=payment_type,
        subtotal=subtotal,
        discount=discount,
        total=total,
        paid_amount=paid_amount,
        status=SalesInvoice.Status.CONFIRMED,
        created_by=user,
    )

    for line in cart:
        item = Item.objects.select_for_update().get(pk=line["item_id"])
        stock, _ = Stock.objects.select_for_update().get_or_create(item=item, warehouse=warehouse)
        if stock.quantity < line["quantity"]:
            raise InsufficientStockError(
                f"Not enough stock for {item.name} at {warehouse.name} "
                f"(have {stock.quantity}, need {line['quantity']})."
            )
        stock.quantity -= line["quantity"]
        stock.save()

        SalesInvoiceItem.objects.create(
            invoice=invoice, item=item, quantity=line["quantity"], unit_price=line["unit_price"],
            unit_cost=item.cost_price,
        )

    due = total - paid_amount
    if party and due != 0:
        LedgerEntry.objects.create(
            party=party,
            date=invoice.date,
            entry_type=LedgerEntry.EntryType.DEBIT if due > 0 else LedgerEntry.EntryType.CREDIT,
            amount=abs(due),
            reference=invoice.invoice_no,
            description=f"Sales invoice {invoice.invoice_no}",
            created_by=user,
        )

    if payment_type == SalesInvoice.PaymentType.CASH and paid_amount > 0:
        CashBookEntry.objects.create(
            warehouse=warehouse,
            date=invoice.date,
            entry_type=CashBookEntry.EntryType.IN,
            amount=paid_amount,
            category="Sales",
            reference=invoice.invoice_no,
            description=f"Sale {invoice.invoice_no}" + (f" ({party.name})" if party else ""),
            created_by=user,
        )

    cart.clear()
    return invoice


CENT = Decimal("0.01")
SALES_RETURN_CATEGORY = "Sales return"


def returnable_lines(invoice):
    """Invoice lines with how much has been returned already and what's left."""
    returned = dict(
        SalesReturnItem.objects.filter(invoice_item__invoice=invoice)
        .values_list("invoice_item").annotate(q=Sum("quantity"))
    )
    lines = []
    for line in invoice.items.select_related("item", "item__unit").order_by("id"):
        done = returned.get(line.id, Decimal("0"))
        lines.append({"line": line, "returned": done, "returnable": line.quantity - done})
    return lines


@transaction.atomic
def complete_return(*, invoice, quantities, refund_mode, reason, user):
    """Take goods back against `invoice`.

    quantities: {invoice_item_id: Decimal}. Stock goes back to the invoice's
    warehouse. The refund is the price actually paid (the invoice discount is
    shared across lines). A walk-in customer is refunded the way they paid; a
    customer with a khata can be refunded in cash or have their due reduced.
    """
    invoice = SalesInvoice.objects.select_for_update().get(pk=invoice.pk)
    if invoice.status == SalesInvoice.Status.CANCELLED:
        raise ValueError("Everything on this invoice has already been returned.")
    if refund_mode not in SalesReturn.RefundMode.values:
        raise ValueError("Choose how to refund the customer.")
    if invoice.party is None and refund_mode == SalesReturn.RefundMode.KHATA:
        raise ValueError("A walk-in customer has no khata. Refund them instead.")

    # Share of the invoice discount carried by each taka of goods.
    factor = (invoice.total / invoice.subtotal) if invoice.subtotal else Decimal("1")
    picked = []
    for entry in returnable_lines(invoice):
        qty = quantities.get(entry["line"].id, Decimal("0"))
        if qty < 0:
            raise ValueError("Return quantities can't be negative.")
        if qty > entry["returnable"]:
            raise ValueError(
                f"Only {fmt_qty(entry['returnable'])} of {entry['line'].item.name} can be returned."
            )
        if qty > 0:
            picked.append((entry["line"], qty))
    if not picked:
        raise ValueError("Enter a quantity for at least one item.")

    sales_return = create_with_invoice_no(
        SalesReturn, "SR", invoice.warehouse, number_field="return_no",
        invoice=invoice,
        date=timezone.localdate(),
        refund_mode=refund_mode,
        reason=reason[:255],
        created_by=user,
    )
    total = Decimal("0")
    for line, qty in picked:
        unit_price = (line.unit_price * factor).quantize(CENT, ROUND_HALF_UP)
        SalesReturnItem.objects.create(
            sales_return=sales_return, invoice_item=line, item=line.item,
            quantity=qty, unit_price=unit_price, unit_cost=line.unit_cost,
        )
        stock, _ = Stock.objects.select_for_update().get_or_create(item=line.item, warehouse=invoice.warehouse)
        stock.quantity += qty
        stock.save()
        total += qty * unit_price
    total = total.quantize(CENT, ROUND_HALF_UP)
    sales_return.total = total
    sales_return.save(update_fields=["total"])

    label = f"Return {sales_return.return_no} (invoice {invoice.invoice_no})"
    if refund_mode == SalesReturn.RefundMode.KHATA:
        LedgerEntry.objects.create(
            party=invoice.party, date=sales_return.date, entry_type=LedgerEntry.EntryType.CREDIT,
            amount=total, reference=sales_return.return_no, description=label, created_by=user,
        )
    elif invoice.party is not None or invoice.payment_type == SalesInvoice.PaymentType.CASH:
        # Cash leaves the drawer. (A walk-in who paid by bKash/card is refunded
        # the same way, outside the cash book.)
        CashBookEntry.objects.create(
            warehouse=invoice.warehouse, date=sales_return.date, entry_type=CashBookEntry.EntryType.OUT,
            amount=total, category=SALES_RETURN_CATEGORY, reference=sales_return.return_no,
            description=label, created_by=user,
        )

    if all(e["returnable"] == 0 for e in returnable_lines(invoice)):
        invoice.status = SalesInvoice.Status.CANCELLED
        invoice.save(update_fields=["status"])
    return sales_return
