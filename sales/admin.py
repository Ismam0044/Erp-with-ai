from django.contrib import admin

from core.admin_utils import ReadOnlyAdmin

from .models import SalesInvoice, SalesInvoiceItem, SalesReturn, SalesReturnItem


class SalesInvoiceItemInline(admin.TabularInline):
    model = SalesInvoiceItem
    extra = 1


@admin.register(SalesInvoice)
class SalesInvoiceAdmin(admin.ModelAdmin):
    list_display = ("invoice_no", "warehouse", "party", "date", "payment_type", "total", "paid_amount", "status")
    list_filter = ("warehouse", "payment_type", "status", "date")
    search_fields = ("invoice_no", "party__name")
    inlines = [SalesInvoiceItemInline]


class SalesReturnItemInline(admin.TabularInline):
    model = SalesReturnItem
    extra = 0
    readonly_fields = ("item", "quantity", "unit_price", "unit_cost")
    exclude = ("invoice_item",)


@admin.register(SalesReturn)
class SalesReturnAdmin(ReadOnlyAdmin):
    list_display = ("return_no", "invoice", "warehouse", "date", "refund_mode", "total", "created_by")
    list_filter = ("warehouse", "refund_mode", "date")
    search_fields = ("return_no", "invoice__invoice_no", "invoice__party__name")
    inlines = [SalesReturnItemInline]
