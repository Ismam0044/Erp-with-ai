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

    if user.role == user.Role.OWNER or not user.assigned_warehouses.exists():
        return Warehouse.objects.filter(is_active=True)
    return user.assigned_warehouses.filter(is_active=True)
