from django.contrib import admin
from .models import VastAIConnection


@admin.register(VastAIConnection)
class VastAIConnectionAdmin(admin.ModelAdmin):
    list_display = ("user", "created_at", "updated_at", "last_validated_at", "has_stored_token")
    list_filter = ("created_at", "last_validated_at")
    search_fields = ("user__email",)
    readonly_fields = ("api_token_ciphertext", "created_at", "updated_at", "last_validated_at", "user")
    ordering = ("-created_at",)

    def has_stored_token(self, obj):
        return obj.has_stored_token
    has_stored_token.boolean = True
    has_stored_token.short_description = "Has Token"

    def has_add_permission(self, request):
        # Prevent creating connections via admin (user creates via profile)
        return False

    def has_change_permission(self, request, obj=None):
        # Allow viewing but not editing (token management via profile only)
        return False

    def has_delete_permission(self, request, obj=None):
        # Allow deletion via admin if needed
        return True