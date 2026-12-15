"""Module routes. In the host project: ``path("api/billing/", include("billing.urls"))``."""
from django.urls import path

from . import views as v

urlpatterns = [
    path("me/", v.MeView.as_view(), name="billing-me"),
    path("clients/", v.ClientListView.as_view(), name="billing-clients"),
    path("clients/from-quote/", v.FromQuoteView.as_view(), name="billing-from-quote"),
    path("clients/<int:pk>/", v.ClientDetailView.as_view(), name="billing-client"),
    path("clients/<int:pk>/vehicles/", v.VehiclesView.as_view(), name="billing-vehicles"),
    path("clients/<int:pk>/vehicles/lcc/", v.VehiclesLccView.as_view(), name="billing-vehicles-lcc"),
    path("clients/<int:pk>/vehicles/template/", v.VehiclesTemplateView.as_view(), name="billing-vehicles-template"),
    path("clients/<int:pk>/vehicles/upload/", v.VehiclesUploadView.as_view(), name="billing-vehicles-upload"),
    path("clients/<int:pk>/activate/", v.ActivateView.as_view(), name="billing-activate"),
    path("clients/<int:pk>/status/", v.ClientStatusView.as_view(), name="billing-client-status"),
    path("clients/<int:pk>/history/", v.ClientHistoryView.as_view(), name="billing-client-history"),
    path("periods/", v.BillingOverviewView.as_view(), name="billing-overview"),
    path("preliquidations/", v.PreliquidationOpenView.as_view(), name="billing-preliquidation-open"),
    path("preliquidations/<int:pk>/", v.PreliquidationView.as_view(), name="billing-preliquidation"),
    path("preliquidations/<int:pk>/gps/", v.GpsView.as_view(), name="billing-gps"),
    path("preliquidations/<int:pk>/upload/", v.KmUploadView.as_view(), name="billing-km-upload"),
    path("preliquidations/<int:pk>/template/", v.KmTemplateView.as_view(), name="billing-km-template"),
    path("preliquidations/<int:pk>/breakdown/", v.BreakdownView.as_view(), name="billing-breakdown"),
    path("preliquidations/<int:pk>/breakdown/send/", v.BreakdownSendView.as_view(), name="billing-breakdown-send"),
    path("preliquidations/<int:pk>/readings/", v.ReadingsView.as_view(), name="billing-readings"),
    path("preliquidations/<int:pk>/submit/", v.SubmitView.as_view(), name="billing-submit"),
    path("preliquidations/<int:pk>/approve/", v.ApproveView.as_view(), name="billing-approve"),
    path("preliquidations/<int:pk>/return/", v.ReturnView.as_view(), name="billing-return"),
    path("preliquidations/<int:pk>/reopen/", v.ReopenView.as_view(), name="billing-reopen"),
]
