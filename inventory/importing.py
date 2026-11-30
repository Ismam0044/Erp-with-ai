"""Bulk item import from an Excel sheet (for setting up a store's catalogue)."""
from decimal import Decimal, InvalidOperation

from django.db import transaction

from .models import Item, ItemGroup, StockAdjustment, Unit
from .services import adjust_stock

COLUMNS = ["Name", "Code / barcode", "Group", "Unit", "Cost price", "Sale price", "Reorder at", "Opening stock"]
REQUIRED = {"Name", "Group", "Unit", "Sale price"}
MAX_ROWS = 5000
EXAMPLE_ROWS = [
    ["Miniket Rice 5kg", "8941100500017", "Rice & Grains", "bag", 420, 480, 10, 25],
    ["Soybean Oil 1L", "8941100600014", "Cooking Oil", "btl", 165, 180, 12, 40],
    ["Lux Soap 100g", "", "Personal Care", "pcs", 48, 55, 20, 60],
]


class ImportProblem(Exception):
    """The sheet can't be imported; `errors` lists what to fix, by row."""

    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = errors


def _decimal(value, label, row, errors, required=False):
    if value in (None, ""):
        if required:
            errors.append(f"Row {row}: {label} is missing.")
        return Decimal("0")
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        errors.append(f"Row {row}: {label} “{value}” isn't a number.")
        return Decimal("0")
    if number < 0:
        errors.append(f"Row {row}: {label} can't be negative.")
    return number


def read_rows(upload):
    """Parse and validate the sheet. Returns a list of clean row dicts or raises ImportProblem."""
    from openpyxl import load_workbook

    try:
        ws = load_workbook(upload, read_only=True, data_only=True).active
    except Exception:  # noqa: BLE001 - any parse failure means "not a usable .xlsx"
        raise ImportProblem(["That file isn't an Excel (.xlsx) workbook. Download the template and fill that in."])

    rows = ws.iter_rows(values_only=True)
    header_map, header_row = None, 0
    for header_row, values in enumerate(rows, start=1):
        names = [str(v).strip().lower() if v is not None else "" for v in values]
        if "name" in names and "sale price" in names:
            header_map = {}
            for col in COLUMNS:
                key = col.lower()
                alt = key.split(" / ")[0]  # "code / barcode" also matches "code"
                for idx, n in enumerate(names):
                    if n in (key, alt):
                        header_map[col] = idx
            break
        if header_row > 10:
            break
    if not header_map:
        raise ImportProblem(["Couldn't find the header row. It needs at least “Name” and “Sale price” columns."])
    missing = REQUIRED - header_map.keys()
    if missing:
        raise ImportProblem([f"Missing column(s): {', '.join(sorted(missing))}."])

    errors, clean, seen_codes = [], [], {}
    for row_no, values in enumerate(rows, start=header_row + 1):
        get = lambda col: (values[header_map[col]] if col in header_map and header_map[col] < len(values) else None)  # noqa: E731
        name = str(get("Name") or "").strip()
        if not name and not any(v not in (None, "") for v in values):
            continue  # blank line
        if len(clean) >= MAX_ROWS:
            errors.append(f"More than {MAX_ROWS} items: split the file.")
            break
        if not name:
            errors.append(f"Row {row_no}: Name is missing.")
        code = str(get("Code / barcode") or "").strip()
        if code.endswith(".0") and code[:-2].isdigit():
            code = code[:-2]  # Excel turned a barcode into a number
        if code:
            if code.lower() in seen_codes:
                errors.append(f"Row {row_no}: code {code} is also on row {seen_codes[code.lower()]}.")
            seen_codes[code.lower()] = row_no
        group = str(get("Group") or "").strip()
        unit = str(get("Unit") or "").strip()
        if not group:
            errors.append(f"Row {row_no}: Group is missing.")
        if not unit:
            errors.append(f"Row {row_no}: Unit is missing.")
        clean.append({
            "row": row_no, "name": name[:150], "code": code[:50] or None, "group": group[:100], "unit": unit[:10],
            "cost_price": _decimal(get("Cost price"), "Cost price", row_no, errors),
            "sale_price": _decimal(get("Sale price"), "Sale price", row_no, errors, required=True),
            "reorder_level": _decimal(get("Reorder at"), "Reorder at", row_no, errors),
            "opening_stock": _decimal(get("Opening stock"), "Opening stock", row_no, errors),
        })
    if errors:
        raise ImportProblem(errors[:50] + ([f"…and {len(errors) - 50} more."] if len(errors) > 50 else []))
    if not clean:
        raise ImportProblem(["The sheet has no items under the header row."])
    return clean


@transaction.atomic
def import_items(rows, *, warehouse, user):
    """Create new items / update existing ones (matched by code, else by name).

    Opening stock is only set for items that are new. All or nothing.
    """
    groups = {g.name.lower(): g for g in ItemGroup.objects.all()}
    units = {u.short_name.lower(): u for u in Unit.objects.all()}
    created = updated = 0
    for r in rows:
        group = groups.get(r["group"].lower())
        if not group:
            group = groups[r["group"].lower()] = ItemGroup.objects.create(name=r["group"])
        unit = units.get(r["unit"].lower())
        if not unit:
            unit = units[r["unit"].lower()] = Unit.objects.create(name=r["unit"], short_name=r["unit"])

        item = None
        if r["code"]:
            item = Item.objects.filter(code__iexact=r["code"]).first()
        if item is None:
            # Same name and no code yet: it's the same product (a code may be added now).
            item = Item.objects.filter(name__iexact=r["name"], code__isnull=True).first()
        fields = dict(name=r["name"], group=group, unit=unit, cost_price=r["cost_price"],
                      sale_price=r["sale_price"], reorder_level=r["reorder_level"], is_active=True)
        if item:
            for k, v in fields.items():
                setattr(item, k, v)
            if r["code"]:
                item.code = r["code"]
            item.save()
            updated += 1
        else:
            item = Item.objects.create(code=r["code"], **fields)
            created += 1
            if r["opening_stock"] > 0 and warehouse:
                adjust_stock(warehouse=warehouse, item=item, new_quantity=r["opening_stock"],
                             reason=StockAdjustment.Reason.OPENING, user=user, note="Excel import")
    return created, updated
