from django.contrib import admin
from .models import VastAIConnection


@admin.register(VastAIConnection)
class VastAIConnectionAdmin(admin.ModelAdmin):
    list_display = ("user", "created_at", "updated_at", "last_validated_at", "has_stored_token")
    list_filter = ("created_at", "last_validated_at")
    search_fields = ("user__email",)
    readonly_fields = ("api_token_ciphertext", "created_at", "updated_at", "last_validated_at", "user")
    ordering = ("-created_at",)
    # Show connection metadata, not encrypted credential material.
    fields = ("user", "has_stored_token", "created_at", "updated_at", "last_validated_at")
    readonly_fields = fields

    @admin.display(boolean=True, description="Has token")
    def has_stored_token(self, obj):
        return obj.has_stored_token

    def has_add_permission(self, request):
        # Prevent creating connections via admin (user creates via profile)
        return False

    def has_change_permission(self, request, obj=None):
        # Allow viewing but not editing (token management via profile only)
        return False

    def has_delete_permission(self, request, obj=None):
        # Do not allow deletion via admin
        return False
