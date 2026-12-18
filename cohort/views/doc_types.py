from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from admin_cohort.permissions import IsAuthenticated
from cohort.services.doc_types import get_doc_types


class DocTypesView(APIView):
    """Référentiel des types de documents : chapitres (parents) et types (enfants rattachés à un chapitre par son libellé)."""

    permission_classes = [IsAuthenticated]
    swagger_tags = ["Document types"]

    @extend_schema(responses={status.HTTP_200_OK: dict})
    def get(self, request, *args, **kwargs):
        return Response(get_doc_types())
