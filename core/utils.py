def resolve_warehouse(queryset, raw_id):
    """Safely look up a warehouse by a possibly-empty/invalid raw id from a form."""
    if not raw_id:
        return None
    try:
        return queryset.filter(pk=raw_id).first()
    except (ValueError, TypeError):
        return None


def accessible_warehouses(user):
    """Active warehouses this user may work with. Owners, and users with no
    assigned warehouses (typically managers), see all of them."""
    from core.models import Warehouse

    # Cached on the user object (i.e. per request): POS/cart views call this
    # several times per click, and each .exists() is a database round trip.
    if not hasattr(user, "_has_assigned_warehouses"):
        user._has_assigned_warehouses = user.assigned_warehouses.exists()
    if user.role == user.Role.OWNER or not user._has_assigned_warehouses:
        return Warehouse.objects.filter(is_active=True)
    return user.assigned_warehouses.filter(is_active=True)


def date_param(request, name, default):
    """A YYYY-MM-DD query parameter as a date; `default` if missing or invalid.

    Querying a DateField with a malformed string raises ValidationError (a 500),
    so every report/filter date goes through here.
    """
    from datetime import date

    raw = request.GET.get(name)
    if raw:
        try:
            return date.fromisoformat(raw)
        except ValueError:
            pass
    return default


def item_by_code(code):
    """The active item whose code/barcode is exactly `code` (case-insensitive), or None."""
    from inventory.models import Item

    code = (code or "").strip()
    if not code:
        return None
    return Item.objects.filter(is_active=True, code__iexact=code).select_related("unit").first()


def scan_not_found(code):
    """Empty htmx response that pops an error toast; nothing in the cart changes."""
    import json

    from django.http import HttpResponse

    response = HttpResponse(status=204)
    message = f"No item with code \"{code.strip()}\"."
    response["HX-Trigger"] = json.dumps({"erp:toast": {"level": "error", "message": message}})
    return response


def scanned_trigger(response, item):
    """Tell the page which item a barcode scan added (it highlights the cart line)."""
    import json

    response["HX-Trigger"] = json.dumps({"erp:scanned": {"itemId": str(item.id), "name": item.name}})
    return response


def fmt_qty(value):
    """Quantity for messages: 39.00 -> "39", 2.50 -> "2.5"."""
    text = f"{value:,.2f}"
    return text.rstrip("0").rstrip(".") if "." in text else text
