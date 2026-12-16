from rest_framework.permissions import IsAuthenticated

from accesses.services.accesses import accesses_service


class FeatureFlagsManagementPermission(IsAuthenticated):
    """Full admins and users with the right to manage feature flags, also on direct API calls"""

    def has_permission(self, request, view):
        authenticated = super().has_permission(request, view)
        return authenticated and accesses_service.user_can_manage_feature_flags(request.user)
