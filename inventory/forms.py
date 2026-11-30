from decimal import Decimal

from django import forms

from .models import Item, ItemGroup, StockAdjustment, Unit


class StyledFormMixin:
    """Give every widget the app's input styling."""

    def style_fields(self):
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault("class", "size-4 rounded accent-brand-600")
            else:
                widget.attrs.setdefault("class", "input")
            if isinstance(widget, forms.NumberInput):
                widget.attrs["class"] += " num"


class ItemForm(StyledFormMixin, forms.ModelForm):
    """Create/edit an item. A new group or unit can be typed in instead of picked."""

    new_group = forms.CharField(max_length=100, required=False, label="Or new group")
    new_unit = forms.CharField(max_length=10, required=False, label="Or new unit",
                               help_text="Short name, e.g. pcs, kg, ltr")
    opening_stock = forms.DecimalField(max_digits=12, decimal_places=2, min_value=0, required=False,
                                       label="Opening stock")

    class Meta:
        model = Item
        fields = ["name", "code", "group", "unit", "cost_price", "sale_price", "reorder_level", "is_active"]
        labels = {
            "code": "Code / barcode",
            "cost_price": "Cost price",
            "sale_price": "Sale price",
            "reorder_level": "Reorder at",
            "is_active": "Active (shown in POS and purchase)",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["group"].required = False
        self.fields["unit"].required = False
        self.fields["group"].queryset = ItemGroup.objects.order_by("name")
        self.fields["unit"].queryset = Unit.objects.order_by("short_name")
        self.fields["group"].empty_label = "Choose a group…"
        self.fields["unit"].empty_label = "Choose a unit…"
        self.fields["code"].required = False
        # Scanners type the code then press Enter; that mustn't submit the form.
        self.fields["code"].widget.attrs.update({"data-scan-field": "", "autocomplete": "off"})
        for name in ("cost_price", "sale_price", "reorder_level"):
            self.fields[name].min_value = 0
            self.fields[name].widget.attrs.update(min="0", step="0.01")
        if self.instance.pk:
            del self.fields["opening_stock"]
        self.style_fields()

    def clean_code(self):
        code = (self.cleaned_data.get("code") or "").strip()
        if not code:
            return None  # NULL, so many items can have no code despite the unique constraint
        clash = Item.objects.filter(code__iexact=code).exclude(pk=self.instance.pk).first()
        if clash:
            raise forms.ValidationError(f"“{clash.name}” already uses this code.")
        return code

    def clean(self):
        data = super().clean()
        for field, new_field in (("group", "new_group"), ("unit", "new_unit")):
            if not data.get(field) and not (data.get(new_field) or "").strip():
                self.add_error(field, "Pick one or type a new one.")
        cost, sale = data.get("cost_price"), data.get("sale_price")
        if cost is not None and sale is not None and sale < cost:
            # Allowed (clearance sales happen), but say so.
            self.loss_warning = True
        return data

    def save(self, commit=True):
        item = super().save(commit=False)
        new_group = (self.cleaned_data.get("new_group") or "").strip()
        new_unit = (self.cleaned_data.get("new_unit") or "").strip()
        if new_group:
            item.group, _ = ItemGroup.objects.get_or_create(name=new_group)
        if new_unit:
            item.unit = Unit.objects.filter(short_name__iexact=new_unit).first() or Unit.objects.create(
                name=new_unit, short_name=new_unit
            )
        if commit:
            item.save()
        return item


class StockAdjustmentForm(StyledFormMixin, forms.Form):
    warehouse = forms.ModelChoiceField(queryset=None)
    item = forms.ModelChoiceField(queryset=Item.objects.filter(is_active=True).order_by("name"))
    counted_quantity = forms.DecimalField(max_digits=12, decimal_places=2, min_value=0,
                                          label="New quantity on hand")
    reason = forms.ChoiceField(choices=[c for c in StockAdjustment.Reason.choices if c[0] != "OPENING"])
    note = forms.CharField(max_length=255, required=False)

    def __init__(self, *args, warehouses, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["warehouse"].queryset = warehouses
        self.fields["warehouse"].empty_label = None  # default to the first warehouse
        self.fields["item"].empty_label = "Choose an item…"
        self.fields["counted_quantity"].widget.attrs.update(step="0.01", min="0")
        self.style_fields()

    def clean_counted_quantity(self):
        return self.cleaned_data["counted_quantity"] or Decimal("0")
