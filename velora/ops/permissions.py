from rest_framework.permissions import BasePermission


class IsVeloraStaff(BasePermission):
    """Only the Velora team (accounts with "staff status") may use the admin console."""

    message = 'Only the Velora team can open the admin console.'

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_active and user.is_staff)
