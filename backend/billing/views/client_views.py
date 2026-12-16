"""Client ViewSet: commercial conditions, quote onboarding, fleet, lifecycle and history."""
from __future__ import annotations

from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from quoting.models import Quote

from .. import tabular
from ..permissions import CanActivate
from ..repositories import ClientRepository, EventRepository
from ..serializers import (
    ClientDetailSerializer,
    ClientListSerializer,
    ClientWriteSerializer,
    EventSerializer,
    VehiclesSerializer,
)
from ..services import BusinessError, client_service, fleet_service
from .helpers import business_error_response, csv_response, read_uploaded_file, safe_filename


class ClientViewSet(viewsets.GenericViewSet):
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        if self.action == "list":
            queryset = ClientRepository.list_filtered(
                query=(self.request.query_params.get("q") or "").strip(),
                status=self.request.query_params.get("status"),
            )
            return ClientListSerializer.setup_eager_loading(queryset)
        return ClientDetailSerializer.setup_eager_loading(ClientRepository.model.all())

    def _serialize_detail(self, client, *, status_code=status.HTTP_200_OK) -> Response:
        payload = client_service.build_client_detail_data(client)
        return Response(ClientDetailSerializer(payload).data, status=status_code)

    def list(self, request):
        items = [client_service.build_client_summary_data(c) for c in self.get_queryset()]
        return Response(ClientListSerializer(items, many=True).data)

    def create(self, request):
        serializer = ClientWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            client = client_service.save_client(dict(serializer.validated_data), request.user)
        except BusinessError as exc:
            return business_error_response(exc)
        return self._serialize_detail(client, status_code=status.HTTP_201_CREATED)

    def retrieve(self, request, pk=None):
        return self._serialize_detail(self.get_object())

    def update(self, request, pk=None):
        client = self.get_object()
        serializer = ClientWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            client = client_service.save_client(
                dict(serializer.validated_data), request.user, client=client
            )
        except BusinessError as exc:
            return business_error_response(exc)
        return self._serialize_detail(client)

    @action(detail=False, methods=["get", "post"], url_path="from-quote", url_name="from-quote")
    def from_quote(self, request):
        if request.method == "GET":
            quotes = client_service.accepted_quotes_without_client()
            return Response([
                {
                    "id": quote.pk,
                    "number": quote.number,
                    "clientName": quote.acceptance.company_name,
                    "taxId": quote.acceptance.tax_id,
                    "acceptedAt": quote.acceptance.accepted_at.isoformat(),
                    "contractApproved": client_service.contract_approved(quote),
                }
                for quote in quotes
            ])
        quote = get_object_or_404(Quote, pk=request.data.get("quote"))
        try:
            client = client_service.create_from_quote(quote, request.user)
        except BusinessError as exc:
            return business_error_response(exc)
        return self._serialize_detail(client, status_code=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get", "put"], url_path="vehicles", url_name="vehicles")
    def vehicles(self, request, pk=None):
        client = self.get_object()
        if request.method == "GET":
            return Response({
                "version": client.version,
                "vehicles": [
                    {"plate": vehicle.plate, "type": vehicle.vehicle_type, "tires": vehicle.tires}
                    for vehicle in client.vehicles.all()
                ],
            })
        serializer = VehiclesSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            source = serializer.validated_data.get("source")
            provider_name = fleet_service.fleet_provider_info()["name"] or "Lorry Control Center"
            origin = {"lcc": provider_name, "file": "archivo"}.get(source, "")
            result = fleet_service.set_vehicles(
                client,
                serializer.validated_data["vehicles"],
                request.user,
                version=serializer.validated_data.get("version"),
                origin=origin,
                synced=source == "lcc",
            )
        except BusinessError as exc:
            return business_error_response(exc)
        client.refresh_from_db()
        return Response({**result, "version": client.version})

    @action(detail=True, methods=["get"], url_path="vehicles/lcc", url_name="vehicles-lcc")
    def vehicles_lcc(self, request, pk=None):
        client = self.get_object()
        try:
            preview = fleet_service.fleet_from_lcc(client)
        except BusinessError as exc:
            return business_error_response(exc)
        return Response({
            "vehicles": [
                {"plate": v["plate"], "type": v["vehicle_type"], "tires": v["tires"]}
                for v in preview["vehicles"]
            ],
            "unmatched": preview["unmatched"],
            "duplicates": preview["duplicates"],
            "added": preview["added"],
            "removed": preview["removed"],
            "changed": preview["changed"],
            "provider": preview["provider"],
            "simulated": preview["simulated"],
        })

    @action(
        detail=True,
        methods=["get"],
        url_path="vehicles/template",
        url_name="vehicles-template",
    )
    def vehicles_template(self, request, pk=None):
        client = self.get_object()
        filename = f"Flota {safe_filename(client.name)}.csv"
        return csv_response(fleet_service.fleet_template(client), filename)

    @action(
        detail=True,
        methods=["post"],
        url_path="vehicles/upload",
        url_name="vehicles-upload",
        parser_classes=[MultiPartParser, FormParser],
    )
    def vehicles_upload(self, request, pk=None):
        client = self.get_object()
        try:
            filename, data = read_uploaded_file(request)
            vehicles = fleet_service.parse_fleet(client, tabular.read_table(filename, data))
        except (BusinessError, tabular.TableError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            "vehicles": [
                {"plate": v["plate"], "type": v["vehicle_type"], "tires": v["tires"]}
                for v in vehicles
            ]
        })

    @action(
        detail=True,
        methods=["post"],
        url_path="activate",
        url_name="activate",
        permission_classes=[CanActivate],
    )
    def activate(self, request, pk=None):
        client = self.get_object()
        try:
            client = client_service.activate(
                client, request.user, version=request.data.get("version")
            )
        except BusinessError as exc:
            return business_error_response(exc)
        return self._serialize_detail(client)

    @action(detail=True, methods=["post"], url_path="status", url_name="status")
    def status_change(self, request, pk=None):
        client = self.get_object()
        target_status = request.data.get("status")
        if target_status != "review" and not request.user.has_perm("billing.activate_billing"):
            return Response(
                {
                    "detail": (
                        "Solo quien administra la facturación puede suspender, "
                        "reactivar o terminar un cliente."
                    )
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            client = client_service.change_status(
                client,
                target_status,
                request.user,
                request.data.get("note") or "",
                version=request.data.get("version"),
            )
        except BusinessError as exc:
            return business_error_response(exc)
        return self._serialize_detail(client)

    @action(detail=True, methods=["get"], url_path="history", url_name="history")
    def history(self, request, pk=None):
        client = self.get_object()
        events = EventRepository.client_history(client)
        return Response(EventSerializer(events, many=True).data)
