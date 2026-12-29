from django.contrib import admin
from django.shortcuts import render, redirect
from django.contrib import messages
from django.utils.translation import gettext as _
from django.urls import path
from django.utils.html import format_html
from .models import ApiKey, User
from rigs.models import Rig
from django.db import models
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from .forms import AdminUserCreationForm, AdminUserChangeForm



@admin.register(User)
class PlatformUserAdmin(DjangoUserAdmin):

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser

    form = AdminUserChangeForm
    add_form = AdminUserCreationForm

    # ---------------------------------------------------------
    # List view
    # ---------------------------------------------------------

    list_display = (
        "email",
        "username",
        "first_name",
        "last_name",
        "is_active",
        "is_staff",
        "is_superuser",
        "is_admin",
        "date_joined",
    )

    list_display_links = ("email",)

    list_filter = (
        "is_active",
        "is_staff",
        "is_superuser",
        "is_admin",
        "date_joined",
    )

    search_fields = (
        "email",
        "username",
        "first_name",
        "last_name",
    )

    ordering = ("email",)

    list_per_page = 50

    # ---------------------------------------------------------
    # Change user form
    # ---------------------------------------------------------

    fieldsets = DjangoUserAdmin.fieldsets + (
        (
            "Platform Settings",
            {
                "fields": (
                    "is_admin",
                    "electricity_rate_kwh",
                ),
            },
        ),
    )

    readonly_fields = (
        "last_login",
        "date_joined",
    )

    filter_horizontal = (
        "groups",
        "user_permissions",
    )

    # ---------------------------------------------------------
    # Add user form
    # ---------------------------------------------------------

    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "email",
                    "username",
                    "password1",
                    "password2",
                ),
            },
        ),
    )


@admin.register(ApiKey)
class ApiKeyAdmin(admin.ModelAdmin):
    list_display = ['name', 'user', 'is_active', 'rig_count_col', 'transfer_count', 'created_at']
    list_filter = ['is_active', 'user']
    search_fields = ['name', 'base_name', 'user__email']
    readonly_fields = ['key_hash', 'created_at', 'last_used_at', 'revoked_at', 'transfer_count']

    def rig_count_col(self, obj):
        return obj.enrolled_rigs.count()
    rig_count_col.short_description = _('Rigs')

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                '<path:object_id>/transfer/',
                self.admin_site.admin_view(self.transfer_view),
                name='accounts_apikey_transfer',
            ),
        ]
        return custom_urls + urls

    def transfer_view(self, request, object_id):
        key = self.get_object(request, object_id)

        if not key:
            messages.error(request, _('API key not found.'))
            return redirect('admin:accounts_apikey_changelist')

        if request.method == 'POST':
            target_user_id = request.POST.get('target_user')
            if not target_user_id:
                messages.error(request, _('Select a target user.'))
            else:
                try:
                    target_user = User.objects.get(id=target_user_id)
                except User.DoesNotExist:
                    messages.error(request, _('Target user not found.'))
                else:
                    if target_user == key.user:
                        messages.error(request, _('Cannot transfer to the same user.'))
                    else:
                        from .views import _generate_transfer_name

                        old_user = key.user
                        new_name = _generate_transfer_name(key.base_name, target_user)

                        key.user = target_user
                        key.name = new_name
                        key.transfer_count = key.transfer_count + 1
                        key.save(update_fields=['user', 'name', 'transfer_count'])

                        # CRITICAL: Update rig ownership for all enrolled rigs
                        rigs = Rig.objects.filter(enrolled_by_api_key=key)
                        rig_count = rigs.update(owner=target_user)
                        # Invalidate cached rig data (owner changed)
                        from dashboard.views import invalidate_rig_cache
                        for rig in rigs:
                            invalidate_rig_cache(rig.uuid)

                        messages.success(
                            request,
                            _('Key "%(name)s" transferred from %(from)s to %(to)s. %(count)s rig(s) affected.')
                            % {'name': key.name, 'from': old_user.email,
                               'to': target_user.email, 'count': rig_count}
                        )
                        return redirect('admin:accounts_apikey_changelist')

        users = User.objects.exclude(id=key.user.id).order_by('email')
        enrolled_rigs = key.enrolled_rigs.all()

        return render(request, 'admin/accounts/apikey/transfer.html', {
            'key': key,
            'users': users,
            'enrolled_rigs': enrolled_rigs,
            'title': _('Transfer API Key: %(name)s') % {'name': key.name},
        })
