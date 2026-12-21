import json
import logging
import re

from django.http import Http404
from django.utils import timezone
from django.utils.functional import cached_property
from django.conf import settings
from django_filters import rest_framework as filters, OrderingFilter
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from admin_cohort.models import User
from admin_cohort.permissions import UsersPermission
from accesses.services.accesses import accesses_service
from admin_cohort.serializers import (
    UserSerializer,
    UserCheckSerializer,
    UserSearchResultSerializer,
    OnboardingSerializer,
    OnboardingStatusSerializer,
    CharterSignatureSerializer,
)
from admin_cohort.services.users import users_service
from admin_cohort.tools.cache import cache_response
from admin_cohort.exceptions import ServerError
from admin_cohort.tools.request_log_mixin import RequestLogMixin

_logger_info = logging.getLogger(__name__)


class UserFilter(filters.FilterSet):
    username = filters.CharFilter(field_name="username", lookup_expr="icontains")
    firstname = filters.CharFilter(field_name="firstname", lookup_expr="icontains")
    lastname = filters.CharFilter(field_name="lastname", lookup_expr="icontains")
    email = filters.CharFilter(field_name="email", lookup_expr="icontains")
    ordering = OrderingFilter(
        fields=("firstname", "lastname", "username", "email", ("created_by__lastname", "created_by"), ("updated_by__lastname", "updated_by"))
    )

    class Meta:
        model = User
        fields = ["firstname", "lastname", "username", "email"]


extended_schema = extend_schema(tags=["Users"])


@extend_schema_view(
    list=extended_schema,
    retrieve=extended_schema,
    create=extended_schema,
    partial_update=extended_schema,
    check_user_exists=extended_schema,
)
class UserViewSet(RequestLogMixin, viewsets.ModelViewSet):
    queryset = User.objects.all()
    serializer_class = UserSerializer
    lookup_field = "username"
    filterset_class = UserFilter
    search_fields = UserFilter.Meta.fields
    permission_classes = (UsersPermission,)
    http_method_names = ["post", "get", "patch"]
    logging_methods = ["POST", "PATCH"]

    def get_serializer_context(self):
        return {"request": self.request}

    @cached_property
    def can_list_users(self) -> bool:
        user = self.request.user
        return isinstance(user, User) and accesses_service.user_can_list_users(user)

    @cached_property
    def exact_match_only(self) -> bool:
        """Without a right to list the users, the list only finds users with an access by an exact APH, name or email"""
        if getattr(self, "swagger_fake_view", False) or getattr(self, "action", None) != "list":
            return False
        return not self.can_list_users

    def cache_key_parts(self) -> tuple:
        """
        The list depends on the caller's rights. A role edited or an access expired clears no cache of the users,
        so the mode is in the key: a user who lost the right is not served the full list from the cache
        """
        return ("exact" if self.exact_match_only else "full",)

    def get_serializer_class(self):
        if self.exact_match_only:
            return UserSearchResultSerializer
        return super().get_serializer_class()

    def filter_queryset(self, queryset):
        if self.exact_match_only:
            # neither the partial search nor the filters on the fields: they would list the users again
            return users_service.filter_exact_match(queryset=queryset, term=self.request.query_params.get("search", ""))
        return super().filter_queryset(queryset)

    def get_queryset(self):
        # todo : to test manual_only
        manual_only = json.loads(self.request.GET.get("manual_only", "false"))
        with_access = self.exact_match_only or json.loads(self.request.GET.get("with_access", "false"))
        base_results = super().get_queryset()
        if manual_only:
            base_results = base_results.filter(profiles__source="Manual")
        if with_access:
            now = timezone.now()
            base_results = base_results.filter(
                profiles__is_active=True, profiles__accesses__start_datetime__lte=now, profiles__accesses__end_datetime__gte=now
            )
        if self.action == "retrieve" and not self.can_list_users:
            # another user's details are not found rather than forbidden: no way to tell whether an APH exists
            base_results = base_results.filter(pk=self.request.user.pk)
        return base_results.select_related("created_by", "updated_by").distinct()

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user, updated_by=self.request.user)

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    @extend_schema(responses={status.HTTP_201_CREATED: UserSerializer})
    def create(self, request, *args, **kwargs):
        users_service.validate_user_data(data=request.data)
        response = super().create(request, *args, **kwargs)
        users_service.setup_profile(data=request.data)
        _logger_info.info("User created by user %s", request.user.username)
        return response

    @cache_response()
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(responses={status.HTTP_200_OK: UserSerializer})
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @extend_schema(responses={status.HTTP_200_OK: UserCheckSerializer})
    @action(detail=True, methods=["get"], url_path="check")
    def check_user_exists(self, request, *args, **kwargs):
        user, exists, found = None, False, False
        try:
            user = self.get_object().__dict__
            exists = True
        except Http404:
            username = kwargs[self.lookup_field]
            if not (username and re.compile(settings.USERNAME_REGEX).match(username)):
                return Response(data={"message": "Invalid username format"}, status=status.HTTP_400_BAD_REQUEST)
            try:
                user = users_service.try_hooks(username=username)
                found = user is not None
            except ServerError as e:
                return Response(data={"message": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        if user is not None:
            res = {
                "username": user["username"],
                "firstname": user["firstname"],
                "lastname": user["lastname"],
                "email": user["email"],
                "already_exists": exists,
                "found": found,
            }
            return Response(data=UserCheckSerializer(res).data, status=status.HTTP_200_OK)
        return Response(data={"message": "User not found"}, status=status.HTTP_404_NOT_FOUND)

    @extend_schema(tags=["Users"], request=OnboardingSerializer, responses={status.HTTP_200_OK: OnboardingSerializer})
    @action(detail=False, methods=["get", "patch"], url_path="me/onboarding", permission_classes=[IsAuthenticated])
    def me_onboarding(self, request, *args, **kwargs):
        if request.method == "GET":
            return Response(data=OnboardingStatusSerializer(request.user).data, status=status.HTTP_200_OK)
        serializer = OnboardingSerializer(instance=request.user, data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=request.user)
        return Response(data=serializer.data, status=status.HTTP_200_OK)

    @extend_schema(tags=["Users"], request=None, responses={status.HTTP_200_OK: CharterSignatureSerializer})
    @action(detail=False, methods=["post"], url_path="me/onboarding/charter", permission_classes=[IsAuthenticated])
    def sign_charter(self, request, *args, **kwargs):
        serializer = CharterSignatureSerializer(instance=request.user)
        serializer.sign(signed_by=request.user)
        return Response(data=serializer.data, status=status.HTTP_200_OK)
