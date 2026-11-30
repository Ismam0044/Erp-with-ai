from django.conf import settings
from django.db import models
from simple_history.models import HistoricalRecords

from core.models import Warehouse
from inventory.models import Item
from parties.models import Party


class SalesInvoice(models.Model):
    class PaymentType(models.TextChoices):
        CASH = "CASH", "Cash"
        CREDIT = "CREDIT", "Credit"
        BKASH = "BKASH", "bKash"
        NAGAD = "NAGAD", "Nagad"
        CARD = "CARD", "Card"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        CONFIRMED = "CONFIRMED", "Confirmed"
        CANCELLED = "CANCELLED", "Cancelled"

    invoice_no = models.CharField(max_length=30, unique=True)
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="sales_invoices")
    party = models.ForeignKey(Party, on_delete=models.PROTECT, related_name="sales_invoices", null=True, blank=True)
    date = models.DateField()
    payment_type = models.CharField(max_length=20, choices=PaymentType.choices, default=PaymentType.CASH)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    paid_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    history = HistoricalRecords()

    @property
    def due_amount(self):
        return self.total - self.paid_amount

    def __str__(self):
        return self.invoice_no


class SalesInvoiceItem(models.Model):
    invoice = models.ForeignKey(SalesInvoice, on_delete=models.CASCADE, related_name="items")
    item = models.ForeignKey(Item, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    # The item's cost when it was sold, so profit stays right after cost prices change.
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    @property
    def line_total(self):
        return self.quantity * self.unit_price


class SalesReturn(models.Model):
    """Goods brought back against a sales invoice (all or part of it)."""

    class RefundMode(models.TextChoices):
        CASH = "CASH", "Refund cash"
        KHATA = "KHATA", "Reduce customer's due (khata)"

    return_no = models.CharField(max_length=30, unique=True)
    invoice = models.ForeignKey(SalesInvoice, on_delete=models.PROTECT, related_name="returns")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="sales_returns")
    date = models.DateField()
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    refund_mode = models.CharField(max_length=10, choices=RefundMode.choices, default=RefundMode.CASH)
    reason = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    history = HistoricalRecords()

    def __str__(self):
        return self.return_no


class SalesReturnItem(models.Model):
    sales_return = models.ForeignKey(SalesReturn, on_delete=models.CASCADE, related_name="items")
    invoice_item = models.ForeignKey(SalesInvoiceItem, on_delete=models.PROTECT, related_name="return_lines")
    item = models.ForeignKey(Item, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    # Price actually charged per unit (after the invoice's discount share).
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    @property
    def line_total(self):
        return self.quantity * self.unit_price
