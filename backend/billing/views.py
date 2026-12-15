from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from quoting.models import Quote
from quoting.serializers import display_name

from . import engine as E
from . import services, tabular
from .conf import setting
from .models import Client, Preliquidation
from .permissions import CanActivate, CanApprove
from .serializers import (BreakdownSendSerializer, ClientWriteSerializer, CommentSerializer, EventSerializer, ReadingsSerializer,
                          VehiclesSerializer, client_detail, client_summary, num, preliquidation_detail)


def _error(e: services.BusinessError):
    return Response({"detail": str(e)}, status=status.HTTP_409_CONFLICT)


def _csv(content: bytes, filename: str) -> HttpResponse:
    r = HttpResponse(content, content_type="text/csv; charset=utf-8")
    r["Content-Disposition"] = f'attachment; filename="{filename}"'
    return r


def _safe(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in " -_" else " " for ch in name).strip()[:60] or "cliente"


def _uploaded(request) -> tuple[str, bytes]:
    f = request.FILES.get("file")
    if not f:
        raise services.BusinessError("Adjunta el archivo.")
    if f.size > setting("MAX_UPLOAD_MB") * 1024 * 1024:
        raise services.BusinessError(f"El archivo supera {setting('MAX_UPLOAD_MB')} MB.")
    return f.name, f.read()


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        u = request.user
        return Response({"id": u.pk, "name": display_name(u),
                         "canActivate": u.has_perm("billing.activate_billing"),
                         "canApprove": u.has_perm("billing.approve_preliquidation")})


class ClientListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = Client.objects.select_related("quote").prefetch_related("lines", "vehicles")
        q = (request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(tax_id__icontains=q) | Q(city__icontains=q))
        st = request.query_params.get("status")
        if st:
            qs = qs.filter(status=st)
        return Response([client_summary(c) for c in qs])

    def post(self, request):
        s = ClientWriteSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        try:
            c = services.save_client(dict(s.validated_data), request.user)
        except services.BusinessError as e:
            return _error(e)
        return Response(client_detail(c), status=status.HTTP_201_CREATED)


class ClientDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        return Response(client_detail(get_object_or_404(Client, pk=pk)))

    def put(self, request, pk):
        c = get_object_or_404(Client, pk=pk)
        s = ClientWriteSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        try:
            c = services.save_client(dict(s.validated_data), request.user, client=c)
        except services.BusinessError as e:
            return _error(e)
        return Response(client_detail(c))


class FromQuoteView(APIView):
    """Accepted offers that do not have a client yet, and creation of the client from one of them."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response([{"id": q.pk, "number": q.number, "clientName": q.acceptance.company_name,
                          "taxId": q.acceptance.tax_id, "acceptedAt": q.acceptance.accepted_at.isoformat(),
                          "contractApproved": _contract_approved(q)}
                         for q in services.accepted_quotes_without_client()])

    def post(self, request):
        quote = get_object_or_404(Quote, pk=request.data.get("quote"))
        try:
            c = services.create_from_quote(quote, request.user)
        except services.BusinessError as e:
            return _error(e)
        return Response(client_detail(c), status=status.HTTP_201_CREATED)


def _contract_approved(quote) -> bool:
    onboarding = getattr(quote, "onboarding", None)
    if not onboarding:
        return False
    return any(c.approvals.count() >= 2 for c in onboarding.contracts.all())


class VehiclesView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        c = get_object_or_404(Client, pk=pk)
        return Response({"version": c.version, "vehicles": [{"plate": v.plate, "type": v.vehicle_type, "tires": v.tires}
                                                             for v in c.vehicles.all()]})

    def put(self, request, pk):
        c = get_object_or_404(Client, pk=pk)
        s = VehiclesSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        try:
            source = s.validated_data.get("source")
            origin = {"lcc": services.fleet_provider_info()["name"] or "Lorry Control Center", "file": "archivo"}.get(source, "")
            result = services.set_vehicles(c, s.validated_data["vehicles"], request.user, version=s.validated_data.get("version"),
                                           origin=origin, synced=source == "lcc")
        except services.BusinessError as e:
            return _error(e)
        c.refresh_from_db()
        return Response({**result, "version": c.version})


class VehiclesLccView(APIView):
    """The fleet as Lorry Control Center reports it, for the user to check; nothing is saved here."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        c = get_object_or_404(Client, pk=pk)
        try:
            r = services.fleet_from_lcc(c)
        except services.BusinessError as e:
            return _error(e)
        return Response({
            "vehicles": [{"plate": v["plate"], "type": v["vehicle_type"], "tires": v["tires"]} for v in r["vehicles"]],
            "unmatched": r["unmatched"], "duplicates": r["duplicates"], "added": r["added"], "removed": r["removed"],
            "changed": r["changed"], "provider": r["provider"], "simulated": r["simulated"],
        })


class VehiclesTemplateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        c = get_object_or_404(Client, pk=pk)
        return _csv(services.fleet_template(c), f"Flota {_safe(c.name)}.csv")


class VehiclesUploadView(APIView):
    """Reads a fleet file and returns the vehicles for the user to check; nothing is saved here."""

    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, pk):
        c = get_object_or_404(Client, pk=pk)
        try:
            name, data = _uploaded(request)
            vehicles = services.parse_fleet(c, tabular.read_table(name, data))
        except (services.BusinessError, tabular.TableError) as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"vehicles": [{"plate": v["plate"], "type": v["vehicle_type"], "tires": v["tires"]} for v in vehicles]})


class ActivateView(APIView):
    permission_classes = [CanActivate]

    def post(self, request, pk):
        c = get_object_or_404(Client, pk=pk)
        try:
            services.check_version(c, request.data.get("version"))
            c = services.activate(c, request.user)
        except services.BusinessError as e:
            return _error(e)
        return Response(client_detail(c))


class ClientStatusView(APIView):
    """draft → review (anyone); active ⇄ suspended and → terminated (billing managers)."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        c = get_object_or_404(Client, pk=pk)
        target = request.data.get("status")
        if target != "review" and not request.user.has_perm("billing.activate_billing"):
            return Response({"detail": "Solo quien administra la facturación puede suspender, reactivar o terminar un cliente."},
                            status=status.HTTP_403_FORBIDDEN)
        try:
            services.check_version(c, request.data.get("version"))
            c = services.change_status(c, target, request.user, request.data.get("note") or "")
        except services.BusinessError as e:
            return _error(e)
        return Response(client_detail(c))


class ClientHistoryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        c = get_object_or_404(Client, pk=pk)
        return Response(EventSerializer(c.events.select_related("user", "preliquidation")[:200], many=True).data)


class BillingOverviewView(APIView):
    """Clients and the state of their preliquidation in a month."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        period = request.query_params.get("period") or ""
        try:
            E.parse_period(period)
        except ValueError:
            return Response({"detail": "Indica el periodo como AAAA-MM."}, status=400)
        rows = []
        for r in services.overview(period):
            c, p = r["client"], r["preliquidation"]
            rows.append({"client": {"id": c.pk, "name": c.name, "taxId": c.tax_id, "status": c.status,
                                    "statusLabel": c.get_status_display(), "kmSource": c.km_source,
                                    "vehicles": c.vehicles.count()},
                         "preliquidation": {"id": p.pk, "status": p.status, "statusLabel": p.get_status_display(),
                                            "source": p.source} if p else None,
                         "total": r["total"], "counts": r["counts"],
                         "canOpen": c.status in ("active", "suspended") and (services.first_period(c) or "") <= period})
        return Response({"period": period, "rows": rows})


class PreliquidationOpenView(APIView):
    """Opens (or returns) the preliquidation of a client and month."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        c = get_object_or_404(Client, pk=request.data.get("client"))
        try:
            p = services.open_preliquidation(c, str(request.data.get("period") or ""), request.user)
        except services.BusinessError as e:
            return _error(e)
        return Response({"id": p.pk}, status=status.HTTP_201_CREATED)


class PreliquidationView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        p = get_object_or_404(Preliquidation.objects.select_related("client"), pk=pk)
        return Response(preliquidation_detail(p, request.user))


class _PreliqAction(APIView):
    permission_classes = [IsAuthenticated]

    def act(self, request, p):
        raise NotImplementedError

    def post(self, request, pk):
        p = get_object_or_404(Preliquidation.objects.select_related("client"), pk=pk)
        try:
            p = self.act(request, p)
        except services.BusinessError as e:
            return _error(e)
        return Response(preliquidation_detail(p, request.user))


class GpsView(_PreliqAction):
    def act(self, request, p):
        return services.fetch_gps(p, request.user, version=request.data.get("version"))


class KmUploadView(_PreliqAction):
    parser_classes = [MultiPartParser, FormParser]

    def act(self, request, p):
        try:
            name, data = _uploaded(request)
            parsed = tabular.parse_km(tabular.read_table(name, data))
        except tabular.TableError as e:
            raise services.BusinessError(str(e))
        meta = {"file": name[:120], "errors": parsed["errors"][:50], "duplicates": parsed["duplicates"][:50]}
        return services.load_readings(p, parsed["readings"], request.user, "desde archivo", meta,
                                      version=request.data.get("version"))


class ReadingsView(_PreliqAction):
    def act(self, request, p):
        s = ReadingsSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return services.update_readings(p, s.validated_data["changes"], request.user, version=s.validated_data["version"])


class SubmitView(_PreliqAction):
    def act(self, request, p):
        return services.submit(p, request.user, version=request.data.get("version"))


class ApproveView(_PreliqAction):
    permission_classes = [CanApprove]

    def act(self, request, p):
        return services.approve(p, request.user, version=request.data.get("version"))


class ReturnView(_PreliqAction):
    permission_classes = [CanApprove]

    def act(self, request, p):
        s = CommentSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return services.return_to_draft(p, request.user, s.validated_data["comment"], version=s.validated_data.get("version"))


class ReopenView(_PreliqAction):
    permission_classes = [CanApprove]

    def act(self, request, p):
        s = CommentSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return services.reopen(p, request.user, s.validated_data["comment"], version=s.validated_data.get("version"))


class KmTemplateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        p = get_object_or_404(Preliquidation.objects.select_related("client"), pk=pk)
        return _csv(services.km_template(p), f"Km {p.period} {_safe(p.client.name)}.csv")


class BreakdownView(APIView):
    """Excel breakdown of the invoice for the client (a draft while the preliquidation is not approved)."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        p = get_object_or_404(Preliquidation.objects.select_related("client"), pk=pk)
        try:
            name, content = services.breakdown_file(p)
        except services.BusinessError as e:
            return _error(e)
        r = HttpResponse(content, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        r["Content-Disposition"] = f'attachment; filename="{_safe(name[:-5])}.xlsx"'
        return r


class BreakdownSendView(_PreliqAction):
    def act(self, request, p):
        s = BreakdownSendSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return services.send_breakdown(p, request.user, s.validated_data["to"], s.validated_data.get("message", ""))


__all__ = ["num"]
