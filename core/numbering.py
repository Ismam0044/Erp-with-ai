from django.db import IntegrityError, transaction
from django.utils import timezone


def create_with_invoice_no(model, prefix, warehouse, *, number_field="invoice_no", **fields):
    """Create a `model` row with the next free invoice number for today, e.g.
    SI-3-20261130-0007.

    The next number follows the highest existing one for this warehouse/day
    (not the row count, which repeats a number once an invoice is deleted or
    re-dated). If two checkouts grab the same number at the same moment, the
    unique constraint rejects one and it simply retries with the next number.
    """
    base = f"{prefix}-{warehouse.id}-{timezone.localdate():%Y%m%d}-"
    for _ in range(10):
        last = (
            model.objects.filter(**{f"{number_field}__startswith": base})
            .order_by(f"-{number_field}").values_list(number_field, flat=True).first()
        )
        number = int(last.rsplit("-", 1)[1]) + 1 if last else 1
        try:
            with transaction.atomic():  # savepoint: a clash doesn't break the outer transaction
                return model.objects.create(**{number_field: f"{base}{number:04d}"}, warehouse=warehouse, **fields)
        except IntegrityError:
            continue
    raise IntegrityError(f"Could not allocate an invoice number for {base}")
