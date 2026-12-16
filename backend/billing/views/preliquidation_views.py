"""Preliquidation ViewSet and monthly BillingOverviewView."""
from __future__ import annotations

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import engine, tabular
from ..permissions import CanApprove
from ..repositories import ClientRepository, PreliquidationRepository
from ..serializers import (
    BreakdownSendSerializer,
    CommentSerializer,
    PreliquidationDetailSerializer,
    ReadingsSerializer,
)
from ..services import BusinessError, breakdown_service, preliquidation_service
from .helpers import business_error_response, csv_response, read_uploaded_file, safe_filename

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class BillingOverviewView(APIView):
    """Clients and the state of their preliquidation in a month."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        period = request.query_params.get("period") or ""
        try:
            engine.parse_period(period)
        except ValueError:
            return Response(
                {"detail": "Indica el periodo como AAAA-MM."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        rows = []
        for item in preliquidation_service.overview(period):
            client = item["client"]
            preliquidation = item["preliquidation"]
            preliq_payload = (
                {
                    "id": preliquidation.pk,
                    "status": preliquidation.status,
                    "statusLabel": preliquidation.get_status_display(),
                    "source": preliquidation.source,
                }
                if preliquidation
                else None
            )
            first = preliquidation_service.first_period(client) or ""
            rows.append({
                "client": {
                    "id": client.pk,
                    "name": client.name,
                    "taxId": client.tax_id,
                    "status": client.status,
                    "statusLabel": client.get_status_display(),
                    "kmSource": client.km_source,
                    "vehicles": len(client.vehicles.all()),
                },
                "preliquidation": preliq_payload,
                "total": item["total"],
                "counts": item["counts"],
                "canOpen": client.status in ("active", "suspended") and first <= period,
            })
        return Response({"period": period, "rows": rows})


class PreliquidationViewSet(viewsets.GenericViewSet):
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return PreliquidationDetailSerializer.setup_eager_loading(
            PreliquidationRepository.model.all()
        )

    def _serialize(self, preliquidation, request) -> Response:
        payload = preliquidation_service.build_preliquidation_detail_data(
            preliquidation, user=request.user
        )
        return Response(PreliquidationDetailSerializer(payload).data)

    def _run_action(self, request, action_fn) -> Response:
        preliquidation = self.get_object()
        try:
            updated = action_fn(preliquidation)
        except BusinessError as exc:
            return business_error_response(exc)
        return self._serialize(updated, request)

    def create(self, request):
        client = get_object_or_404(ClientRepository.model, pk=request.data.get("client"))
        period = str(request.data.get("period") or "")
        try:
            preliquidation = preliquidation_service.open_preliquidation(
                client, period, request.user
            )
        except BusinessError as exc:
            return business_error_response(exc)
        return Response({"id": preliquidation.pk}, status=status.HTTP_201_CREATED)

    def retrieve(self, request, pk=None):
        return self._serialize(self.get_object(), request)

    @action(detail=True, methods=["post"], url_path="gps", url_name="gps")
    def gps(self, request, pk=None):
        return self._run_action(
            request,
            lambda preliq: preliquidation_service.fetch_gps(
                preliq, request.user, version=request.data.get("version")
            ),
        )

    @action(
        detail=True,
        methods=["post"],
        url_path="upload",
        url_name="upload",
        parser_classes=[MultiPartParser, FormParser],
    )
    def upload(self, request, pk=None):
        def _upload(preliq):
            try:
                filename, data = read_uploaded_file(request)
                parsed = tabular.parse_km(tabular.read_table(filename, data))
            except tabular.TableError as exc:
                raise BusinessError(str(exc)) from exc
            meta = {
                "file": filename[:120],
                "errors": parsed["errors"][:50],
                "duplicates": parsed["duplicates"][:50],
            }
            return preliquidation_service.load_readings(
                preliq,
                parsed["readings"],
                request.user,
                "desde archivo",
                meta,
                version=request.data.get("version"),
            )

        return self._run_action(request, _upload)

    @action(detail=True, methods=["get"], url_path="template", url_name="template")
    def template(self, request, pk=None):
        preliquidation = self.get_object()
        filename = f"Km {preliquidation.period} {safe_filename(preliquidation.client.name)}.csv"
        return csv_response(preliquidation_service.km_template(preliquidation), filename)

    @action(detail=True, methods=["get"], url_path="breakdown", url_name="breakdown")
    def breakdown(self, request, pk=None):
        preliquidation = self.get_object()
        try:
            filename, content = breakdown_service.breakdown_file(preliquidation)
        except BusinessError as exc:
            return business_error_response(exc)
        response = HttpResponse(content, content_type=XLSX_CONTENT_TYPE)
        response["Content-Disposition"] = (
            f'attachment; filename="{safe_filename(filename[:-5])}.xlsx"'
        )
        return response

    @action(detail=True, methods=["post"], url_path="breakdown/send", url_name="breakdown-send")
    def breakdown_send(self, request, pk=None):
        serializer = BreakdownSendSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self._run_action(
            request,
            lambda preliq: breakdown_service.send_breakdown(
                preliq,
                request.user,
                serializer.validated_data["to"],
                serializer.validated_data.get("message", ""),
            ),
        )

    @action(detail=True, methods=["post"], url_path="readings", url_name="readings")
    def readings(self, request, pk=None):
        serializer = ReadingsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self._run_action(
            request,
            lambda preliq: preliquidation_service.update_readings(
                preliq,
                serializer.validated_data["changes"],
                request.user,
                version=serializer.validated_data["version"],
            ),
        )

    @action(detail=True, methods=["post"], url_path="submit", url_name="submit")
    def submit(self, request, pk=None):
        return self._run_action(
            request,
            lambda preliq: preliquidation_service.submit(
                preliq, request.user, version=request.data.get("version")
            ),
        )

    @action(
        detail=True,
        methods=["post"],
        url_path="approve",
        url_name="approve",
        permission_classes=[CanApprove],
    )
    def approve(self, request, pk=None):
        return self._run_action(
            request,
            lambda preliq: preliquidation_service.approve(
                preliq, request.user, version=request.data.get("version")
            ),
        )

    @action(
        detail=True,
        methods=["post"],
        url_path="return",
        url_name="return",
        permission_classes=[CanApprove],
    )
    def return_to_draft(self, request, pk=None):
        serializer = CommentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self._run_action(
            request,
            lambda preliq: preliquidation_service.return_to_draft(
                preliq,
                request.user,
                serializer.validated_data["comment"],
                version=serializer.validated_data.get("version"),
            ),
        )

    @action(
        detail=True,
        methods=["post"],
        url_path="reopen",
        url_name="reopen",
        permission_classes=[CanApprove],
    )
    def reopen(self, request, pk=None):
        serializer = CommentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self._run_action(
            request,
            lambda preliq: preliquidation_service.reopen(
                preliq,
                request.user,
                serializer.validated_data["comment"],
                version=serializer.validated_data.get("version"),
            ),
        )
