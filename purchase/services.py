from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from accounts.models import CashBookEntry
from core.numbering import create_with_invoice_no
from inventory.models import Item, Stock
from parties.models import LedgerEntry

from .models import PurchaseInvoice, PurchaseInvoiceItem


def update_average_cost(item, quantity, unit_cost):
    """Move item.cost_price to the weighted average of stock on hand and this purchase.

    Keeps profit right when supplier prices change: 10 on hand at 50 plus 10
    bought at 60 gives a cost of 55. Stock below zero counts as zero.
    """
    on_hand = Stock.objects.filter(item=item).aggregate(q=Sum("quantity"))["q"] or Decimal("0")
    on_hand = max(on_hand, Decimal("0"))
    if on_hand + quantity <= 0:
        return
    average = (on_hand * item.cost_price + quantity * unit_cost) / (on_hand + quantity)
    item.cost_price = average.quantize(Decimal("0.01"), ROUND_HALF_UP)
    item.save(update_fields=["cost_price"])


@transaction.atomic
def complete_purchase(*, warehouse, supplier, paid_amount, discount, cart, user, payment_mode=PurchaseInvoice.PaymentMode.CASH):
    if len(cart) == 0:
        raise ValueError("Cart is empty.")
    if payment_mode not in PurchaseInvoice.PaymentMode.values:
        raise ValueError("Invalid payment mode.")

    subtotal = cart.subtotal
    if discount < 0 or discount > subtotal:
        raise ValueError("Discount must be between 0 and the subtotal.")
    if paid_amount < 0:
        raise ValueError("Paid amount can't be negative.")
    total = subtotal - discount

    invoice = create_with_invoice_no(
        PurchaseInvoice, "PI", warehouse,
        supplier=supplier,
        date=timezone.localdate(),
        subtotal=subtotal,
        discount=discount,
        total=total,
        paid_amount=paid_amount,
        payment_mode=payment_mode,
        status=PurchaseInvoice.Status.CONFIRMED,
        created_by=user,
    )

    # Each line's real cost per unit after its share of the invoice discount.
    factor = (total / subtotal) if subtotal else Decimal("1")
    for line in cart:
        item = Item.objects.select_for_update().get(pk=line["item_id"])
        update_average_cost(item, line["quantity"], line["unit_price"] * factor)
        stock, _ = Stock.objects.select_for_update().get_or_create(item=item, warehouse=warehouse)
        stock.quantity += line["quantity"]
        stock.save()

        PurchaseInvoiceItem.objects.create(
            invoice=invoice, item=item, quantity=line["quantity"], unit_cost=line["unit_price"]
        )

    due = total - paid_amount
    if due != 0:
        # Owing the supplier more (due > 0) lowers the party's balance (CREDIT);
        # overpaying (due < 0) means the supplier now owes the shop (DEBIT).
        LedgerEntry.objects.create(
            party=supplier,
            date=invoice.date,
            entry_type=LedgerEntry.EntryType.CREDIT if due > 0 else LedgerEntry.EntryType.DEBIT,
            amount=abs(due),
            reference=invoice.invoice_no,
            description=f"Purchase invoice {invoice.invoice_no}",
            created_by=user,
        )

    if payment_mode == PurchaseInvoice.PaymentMode.CASH and paid_amount > 0:
        CashBookEntry.objects.create(
            warehouse=warehouse,
            date=invoice.date,
            entry_type=CashBookEntry.EntryType.OUT,
            amount=paid_amount,
            category="Purchase",
            reference=invoice.invoice_no,
            description=f"Payment for purchase {invoice.invoice_no} ({supplier.name})",
            created_by=user,
        )

    cart.clear()
    return invoice
