from django.contrib.auth.forms import UserChangeForm, UserCreationForm

from .models import User


class AdminUserCreationForm(UserCreationForm):
    """User creation form for the custom email-based User model."""

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("email", "username")


class AdminUserChangeForm(UserChangeForm):
    """User change form for the custom User model."""

    class Meta(UserChangeForm.Meta):
        model = User
        fields = "__all__"
