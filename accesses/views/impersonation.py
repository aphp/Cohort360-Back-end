from django.conf import settings
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accesses.models import ImpersonationSession
from accesses.serializers import ImpersonationSessionSerializer, ImpersonationStartSerializer
from accesses.services.impersonation import impersonation_service
from admin_cohort.auth.auth_class import RealUserAuthentication
from admin_cohort.models import User


def seconds_left_header(response_codes: list[int]) -> OpenApiParameter:
    return OpenApiParameter(
        name=settings.IMPERSONATION_EXPIRES_IN_HEADER,
        type=OpenApiTypes.INT,
        location=OpenApiParameter.HEADER,
        response=response_codes,
        description="Seconds left before the impersonation session expires.",
    )


class ImpersonationViewSet(viewsets.GenericViewSet):
    # act as the admin, even if the front still sends X-Impersonate with an expired session
    authentication_classes = [RealUserAuthentication]
    permission_classes = [IsAuthenticated]
    http_method_names = ["post"]

    @staticmethod
    def with_seconds_left(response: Response, session: ImpersonationSession) -> Response:
        response.headers[settings.IMPERSONATION_EXPIRES_IN_HEADER] = str(session.seconds_left())
        return response

    @extend_schema(
        tags=["Impersonation"],
        request=ImpersonationStartSerializer,
        responses={
            status.HTTP_201_CREATED: OpenApiResponse(ImpersonationSessionSerializer, description="The session is open."),
            status.HTTP_403_FORBIDDEN: OpenApiResponse(description="The user lacks the right `right_impersonate`."),
            status.HTTP_404_NOT_FOUND: OpenApiResponse(description="No user with this username."),
        },
        parameters=[seconds_left_header([status.HTTP_201_CREATED])],
        description="Open an impersonation session. The admin's previous one, if still valid, is revoked.",
    )
    @action(detail=False, methods=["post"])
    def start(self, request):
        serializer = ImpersonationStartSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if not impersonation_service.can_impersonate(request.user):
            raise PermissionDenied("Vous n'avez pas le droit d'impersonnifier un autre utilisateur")
        impersonated = get_object_or_404(User, username=serializer.validated_data["username"])
        session = impersonation_service.start(request.user, impersonated)
        return self.with_seconds_left(Response(ImpersonationSessionSerializer(session).data, status=status.HTTP_201_CREATED), session)

    @extend_schema(
        tags=["Impersonation"],
        request=None,
        responses={status.HTTP_204_NO_CONTENT: OpenApiResponse(description="The session is revoked, or there was no valid one.")},
        description="Revoke the admin's impersonation session: call it when the admin clicks Stop, not when the inactivity "
        "timer ends. Never fails, so that the front can always leave the impersonation.",
    )
    @action(detail=False, methods=["post"])
    def stop(self, request):
        impersonation_service.stop(request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)
