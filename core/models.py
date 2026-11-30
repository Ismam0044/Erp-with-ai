from django.contrib.auth.models import AbstractUser
from django.db import models


class Warehouse(models.Model):
    class Type(models.TextChoices):
        WAREHOUSE = "WAREHOUSE", "Warehouse"
        STORE = "STORE", "Store"
        COUNTER = "COUNTER", "Counter"

    name = models.CharField(max_length=100)
    address = models.CharField(max_length=255, blank=True)
    type = models.CharField(max_length=20, choices=Type.choices, default=Type.STORE)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class User(AbstractUser):
    class Role(models.TextChoices):
        OWNER = "OWNER", "Owner"
        MANAGER = "MANAGER", "Manager"
        CASHIER = "CASHIER", "Cashier"
        STOCK_KEEPER = "STOCK_KEEPER", "Stock Keeper"

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.CASHIER)
    # Empty means access to all warehouses (typical for Owner/Manager).
    assigned_warehouses = models.ManyToManyField(Warehouse, blank=True, related_name="staff")
    phone = models.CharField(max_length=20, blank=True)

    def has_warehouse_access(self, warehouse):
        if self.role == self.Role.OWNER or not self.assigned_warehouses.exists():
            return True
        return self.assigned_warehouses.filter(pk=warehouse.pk).exists()

    def save(self, *args, **kwargs):
        # createsuperuser doesn't know about our custom role field, so it would
        # otherwise leave superusers on the CASHIER default. A superuser should
        # always be treated as Owner-equivalent.
        if self.is_superuser:
            self.role = self.Role.OWNER
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.username} ({self.get_role_display()})"


class StoreProfile(models.Model):
    """The shop's own details, printed on receipts. There is only ever one row."""

    name = models.CharField(max_length=100, default="My Store")
    tagline = models.CharField(max_length=150, blank=True, help_text="e.g. Your neighbourhood supershop")
    address = models.CharField(max_length=255, blank=True)
    phone = models.CharField(max_length=50, blank=True)
    email = models.EmailField(blank=True)
    tax_id = models.CharField("BIN / VAT no.", max_length=50, blank=True)
    receipt_footer = models.CharField(max_length=200, default="Thank you for shopping with us!")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Store profile"

    def __str__(self):
        return self.name

    CACHE_KEY = "store_profile"
    CACHE_SECONDS = 300

    def save(self, *args, **kwargs):
        from django.core.cache import cache

        self.pk = 1
        super().save(*args, **kwargs)
        cache.delete(self.CACHE_KEY)

    def delete(self, *args, **kwargs):
        from django.core.cache import cache

        cache.delete(self.CACHE_KEY)
        return super().delete(*args, **kwargs)

    @classmethod
    def load(cls):
        """The store's details, cached: every page shows them and they rarely change.

        Saves clear the cache in this process; other server processes pick up
        a change within CACHE_SECONDS.
        """
        from django.core.cache import cache

        obj = cache.get(cls.CACHE_KEY)
        if obj is None:
            obj, _ = cls.objects.get_or_create(pk=1)
            cache.set(cls.CACHE_KEY, obj, cls.CACHE_SECONDS)
        return obj
