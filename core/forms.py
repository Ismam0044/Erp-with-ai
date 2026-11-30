from django import forms

from .models import StoreProfile


class StoreProfileForm(forms.ModelForm):
    class Meta:
        model = StoreProfile
        fields = ["name", "tagline", "address", "phone", "email", "tax_id", "receipt_footer"]
        labels = {"name": "Store name"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "input")
