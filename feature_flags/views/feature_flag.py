from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from admin_cohort.models import User
from admin_cohort.tools.request_log_mixin import RequestLogMixin
from feature_flags.exceptions import UserAlreadyInList, UserNotInList
from feature_flags.models import FeatureFlag
from feature_flags.permissions import FeatureFlagsManagementPermission
from feature_flags.serializers import FeatureFlagSerializer, FeatureFlagUserAddSerializer, FeatureFlagUserSerializer
from feature_flags.services.feature_flags import feature_flags_service

FORBIDDEN = OpenApiResponse(description="The user has neither the right to manage feature flags nor full admin rights")
NOT_FOUND = OpenApiResponse(description="No such flag, or the flag was removed from the code")
RIGHT_REQUIRED = "Requires the right to manage feature flags or full admin rights."


@extend_schema_view(
    list=extend_schema(
        tags=["Feature flags"],
        summary="List the feature flags",
        description=(
            "Feature flags of Cohort360, for the `Fonctionnalités` screen of the Portail Admin, ordered by label. "
            "Flags removed from the code are not listed. `last_change` is the latest change made from the screen, "
            "null when the flag was never changed. Requires the right to manage feature flags or full admin rights."
        ),
        responses={status.HTTP_200_OK: FeatureFlagSerializer(many=True), status.HTTP_403_FORBIDDEN: FORBIDDEN},
    ),
)
class FeatureFlagViewSet(RequestLogMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = FeatureFlagSerializer
    permission_classes = (FeatureFlagsManagementPermission,)
    lookup_field = "id"
    lookup_value_regex = r"\d+"
    http_method_names = ["get", "post", "patch", "delete"]
    logging_methods = ["POST", "PATCH", "DELETE"]

    def get_permissions(self):
        # Cohort360 reads the flags open to any of its users: only the management routes require the right
        if self.action == "enabled":
            return [IsAuthenticated()]
        return super().get_permissions()

    def get_queryset(self):
        return feature_flags_service.with_last_change(FeatureFlag.objects.all().order_by("label", "id"))

    @extend_schema(
        tags=["Feature flags"],
        summary="Change the state or the audience of a feature flag",
        description=(
            "Only `enabled` and `audience` can be changed with this route, any other field is refused. "
            "The user list is changed with POST /feature-flags/{id}/users/ and DELETE /feature-flags/{id}/users/{username}/. "
            "Each field that really changes writes one history row with the author, in the same transaction as the change: "
            "sending the current value changes nothing and writes no history. "
            "Switching back to `ALL_USERS` keeps the user list. Returns the updated flag. "
            "Requires the right to manage feature flags or full admin rights."
        ),
        request=FeatureFlagSerializer,
        responses={
            status.HTTP_200_OK: FeatureFlagSerializer,
            status.HTTP_400_BAD_REQUEST: OpenApiResponse(description="Nothing to change, a field that cannot be changed, or an invalid value"),
            status.HTTP_403_FORBIDDEN: FORBIDDEN,
            status.HTTP_404_NOT_FOUND: NOT_FOUND,
        },
    )
    def partial_update(self, request, *args, **kwargs):
        flag = self.get_object()
        serializer = self.get_serializer(flag, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        feature_flags_service.update_flag(flag=flag, changes=serializer.validated_data, author=request.user)
        # read again for the new last change
        return Response(data=self.get_serializer(self.get_queryset().get(pk=flag.pk)).data, status=status.HTTP_200_OK)

    @extend_schema(
        methods=["GET"],
        tags=["Feature flags"],
        summary="List the users of a feature flag",
        description=(
            "Users in the list of the flag, ordered by last name, each with `has_active_access`. "
            "The list is kept whatever the audience of the flag. " + RIGHT_REQUIRED
        ),
        responses={
            status.HTTP_200_OK: FeatureFlagUserSerializer(many=True),
            status.HTTP_403_FORBIDDEN: FORBIDDEN,
            status.HTTP_404_NOT_FOUND: NOT_FOUND,
        },
    )
    @extend_schema(
        methods=["POST"],
        tags=["Feature flags"],
        summary="Add a user to the list of a feature flag",
        description=(
            "Adds the user to the list of the flag and writes a `USER_ADDED` history row. "
            "The users to add are found with GET /users/?search=...&with_access=true. "
            "A user already in the list is refused with a 409, for the front to show an information message rather than an error. " + RIGHT_REQUIRED
        ),
        request=FeatureFlagUserAddSerializer,
        responses={
            status.HTTP_201_CREATED: FeatureFlagUserSerializer,
            status.HTTP_400_BAD_REQUEST: OpenApiResponse(description="No username sent"),
            status.HTTP_403_FORBIDDEN: FORBIDDEN,
            status.HTTP_404_NOT_FOUND: OpenApiResponse(description="No such flag, or no such user"),
            status.HTTP_409_CONFLICT: OpenApiResponse(description="The user is already in the list of the flag"),
        },
    )
    @action(detail=True, methods=["get", "post"], url_path="users")
    def users(self, request, *args, **kwargs):
        flag = self.get_object()
        if request.method == "GET":
            page = self.paginate_queryset(feature_flags_service.list_users(flag))
            return self.get_paginated_response(FeatureFlagUserSerializer(page, many=True).data)
        serializer = FeatureFlagUserAddSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = get_object_or_404(User, username=serializer.validated_data["username"])
        try:
            feature_flags_service.add_user(flag=flag, user=user, author=request.user)
        except UserAlreadyInList as e:
            return Response(data={"detail": str(e)}, status=status.HTTP_409_CONFLICT)
        flag_user = feature_flags_service.list_users(flag).get(user=user)
        return Response(data=FeatureFlagUserSerializer(flag_user).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        tags=["Feature flags"],
        summary="Remove a user from the list of a feature flag",
        description="Removes the user from the list of the flag and writes a `USER_REMOVED` history row. " + RIGHT_REQUIRED,
        parameters=[OpenApiParameter("username", OpenApiTypes.STR, OpenApiParameter.PATH, description="Username of the user to remove")],
        responses={
            status.HTTP_204_NO_CONTENT: None,
            status.HTTP_403_FORBIDDEN: FORBIDDEN,
            status.HTTP_404_NOT_FOUND: OpenApiResponse(description="No such flag, or the user is not in its list"),
        },
    )
    @action(detail=True, methods=["delete"], url_path=r"users/(?P<username>[^/]+)")
    def remove_user(self, request, *args, **kwargs):
        flag = self.get_object()
        # a deleted user may still be in the list of the flag: they must remain removable
        user = get_object_or_404(User.objects.all(even_deleted=True), username=kwargs["username"])
        try:
            feature_flags_service.remove_user(flag=flag, user=user, author=request.user)
        except UserNotInList as e:
            return Response(data={"detail": str(e)}, status=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        tags=["Feature flags"],
        summary="Feature flags open to the connected user",
        description=(
            "Keys of the feature flags open to the connected user, for Cohort360 to show or hide its features. "
            "Only the keys are returned, never the user lists. Read on each page load, so that a change made from the Portail Admin "
            "is taken into account at the next page load. Open to any authenticated user."
        ),
        responses={
            status.HTTP_200_OK: OpenApiResponse(
                response={"type": "array", "items": {"type": "string"}},
                examples=[OpenApiExample("Two features open to the user", value=["OTHER_FEATURE", "SOME_FEATURE"])],
            ),
            # the authentication class of the project gives no WWW-Authenticate header: DRF answers 403, not 401
            status.HTTP_403_FORBIDDEN: OpenApiResponse(description="The user is not authenticated"),
        },
    )
    @action(detail=False, methods=["get"], url_path="enabled", pagination_class=None)
    def enabled(self, request, *args, **kwargs):
        return Response(data=feature_flags_service.enabled_keys(request.user), status=status.HTTP_200_OK)
