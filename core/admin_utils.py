from django.contrib import admin


class ReadOnlyAdmin(admin.ModelAdmin):
    """View-only admin for records that move stock or money.

    They're created only through the app's own screens, so the audit trail
    can't be edited or deleted by hand.
    """

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
