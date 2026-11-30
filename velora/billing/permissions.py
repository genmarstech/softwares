from rest_framework.permissions import BasePermission

from .services import SubscriptionRequired, has_workspace_access


class HasWorkspaceAccess(BasePermission):
    """The owner has a plan that is paid up (or within its grace days).

    Answers 402 rather than 403, so the frontend can tell "pay to continue" apart from
    "this is not yours" and send the owner to the plan page.
    """

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if not has_workspace_access(user):
            raise SubscriptionRequired()
        return True

