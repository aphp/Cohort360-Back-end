from django.urls import include, path
from rest_framework.routers import DefaultRouter

from feature_flags.views import FeatureFlagViewSet

router = DefaultRouter()
router.register(r"", FeatureFlagViewSet, basename="feature_flags")

urlpatterns = [path("", include(router.urls))]
