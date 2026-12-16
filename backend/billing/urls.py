"""Module routes. In the host project: ``path("api/billing/", include("billing.urls"))``."""
from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import BillingOverviewView, ClientViewSet, MeView, PreliquidationViewSet

router = DefaultRouter()
router.register(r"clients", ClientViewSet, basename="billing-client")
router.register(r"preliquidations", PreliquidationViewSet, basename="billing-preliquidation")

urlpatterns = [
    path("me/", MeView.as_view(), name="billing-me"),
    path("periods/", BillingOverviewView.as_view(), name="billing-overview"),
    *router.urls,
]
