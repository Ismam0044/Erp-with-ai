from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

# Which roles may use each area of the app. Owners (and superusers, who are
# always saved as Owner) pass every check, so they aren't listed here.
MANAGER = "MANAGER"
CASHIER = "CASHIER"
STOCK_KEEPER = "STOCK_KEEPER"

AREA_ROLES = {
    "sales": (MANAGER, CASHIER),
    "purchase": (MANAGER, STOCK_KEEPER),
    "inventory": (MANAGER, STOCK_KEEPER),
    "parties": (MANAGER, CASHIER),
    # Taking goods back pays money out, so only managers can do it.
    "returns": (MANAGER,),
    # Store details and staff: owner only (owners pass every check).
    "settings": (),
    "accounts": (MANAGER,),
    "reports": (MANAGER,),
    # The chat can read every sales/dues/cash figure, so it's manager-level.
    "assistant_chat": (MANAGER,),
    "assistant_reorder": (MANAGER, STOCK_KEEPER),
    # Confirming a scan creates a purchase, so it follows purchase access.
    "assistant_scan": (MANAGER, STOCK_KEEPER),
}


def user_can(user, area):
    if not user.is_authenticated:
        return False
    if user.is_superuser or user.role == user.Role.OWNER:
        return True
    return user.role in AREA_ROLES[area]


def area_required(area):
    """Restrict a view to the roles allowed for `area` in AREA_ROLES."""
    if area not in AREA_ROLES:
        raise KeyError(f"Unknown permission area: {area}")

    def decorator(view_func):
        @wraps(view_func)
        @login_required
        def _wrapped(request, *args, **kwargs):
            if not user_can(request.user, area):
                raise PermissionDenied
            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorator


def check_warehouse_access(user, warehouse):
    """Raise PermissionDenied if `user` may not act on `warehouse`."""
    if warehouse is None or not user.has_warehouse_access(warehouse):
        raise PermissionDenied


def nav_permissions(request):
    """Template context processor: `can.sales`, `can.reports`, ... for the sidebar."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {"can": {}}
    return {"can": {area: user_can(user, area) for area in AREA_ROLES}}


def store_profile(request):
    """Template context processor: `store` (name, address... for receipts and the sidebar)."""
    from core.models import StoreProfile

    if not hasattr(request, "_store_profile"):
        try:
            request._store_profile = StoreProfile.load()
        except Exception:  # noqa: BLE001 - e.g. before migrations have run
            request._store_profile = StoreProfile(name="My Store")
    return {"store": request._store_profile}
