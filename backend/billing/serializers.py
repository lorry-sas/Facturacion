"""API representation. JSON keys are camelCase, like the quoting module."""
from decimal import Decimal

from rest_framework import serializers

from quoting.serializers import display_name

from . import engine as E
from . import services
from .models import BillingEvent, Client, KmReading, Preliquidation, TariffLine

CLIENT_FIELDS = {
    # api key: model field
    "name": "name", "taxId": "tax_id", "lccClientId": "lcc_client_id", "city": "city", "address": "address", "sector": "sector",
    "contractSignedOn": "contract_signed_on", "contacts": "contacts",
    "scheme": "scheme", "softwarePct": "software_pct", "financeApprovedScheme": "finance_approved_scheme",
    "vatRate": "vat_rate", "kmSource": "km_source", "startDate": "start_date", "termMonths": "term_months",
    "renewalMonths": "renewal_months", "noticeDays": "notice_days", "ipcMonth": "ipc_month", "cutoff": "cutoff",
    "invoiceDays": "invoice_days", "paymentDays": "payment_days", "suspensionDays": "suspension_days",
    "reinstallFee": "reinstall_fee", "gpsPenalty": "gps_penalty", "penaltyPct": "penalty_pct",
    "takeOrPayKm": "take_or_pay_km", "kmFrom": "km_from", "kmTo": "km_to", "kmStep": "km_step",
    "maxKmPerDay": "max_km_per_day", "deviationPct": "deviation_pct", "noSignalDays": "no_signal_days",
    "invoiceEmail": "invoice_email", "poRequired": "po_required", "poNumber": "po_number", "costCenter": "cost_center",
    "withholdingPct": "withholding_pct", "icaPerMille": "ica_per_mille", "vatWithholdingPct": "vat_withholding_pct",
    "invoiceNotes": "invoice_notes",
}
CONTACT_ROLES = ("operations", "billing", "collections")
CONTACT_KEYS = ("name", "title", "phone", "email")


def num(x):
    """Decimal -> float for the JSON response (amounts are shown, never recomputed, by the frontend)."""
    if x is None:
        return None
    return float(x) if isinstance(x, Decimal) else x


class LineSerializer(serializers.Serializer):
    id = serializers.IntegerField(required=False, allow_null=True)
    size = serializers.CharField(max_length=40, allow_blank=True, default="")
    kind = serializers.ChoiceField(choices=["original", "retread", ""], default="")
    tires = serializers.IntegerField(min_value=0, max_value=100000, default=0)
    kmPerMonth = serializers.IntegerField(min_value=0, max_value=100000, default=0, source="km_per_month")
    rates = serializers.DictField(child=serializers.DecimalField(max_digits=12, decimal_places=4, min_value=0, allow_null=True),
                                  default=dict)

    def validate_rates(self, value):
        for k in value:
            if not str(k).isdigit():
                raise serializers.ValidationError("Las filas de la tabla son kilómetros enteros.")
        return value


class ClientWriteSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    taxId = serializers.CharField(max_length=20, source="tax_id")
    lccClientId = serializers.CharField(max_length=40, allow_blank=True, required=False, source="lcc_client_id")
    city = serializers.CharField(max_length=80, allow_blank=True, required=False)
    address = serializers.CharField(max_length=200, allow_blank=True, required=False)
    sector = serializers.CharField(max_length=40, allow_blank=True, required=False)
    contractSignedOn = serializers.DateField(allow_null=True, required=False, source="contract_signed_on")
    contacts = serializers.DictField(required=False)
    scheme = serializers.ChoiceField(choices=[c for c, _ in Client.SCHEMES], required=False)
    softwarePct = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=0, max_value=100, required=False, source="software_pct")
    financeApprovedScheme = serializers.BooleanField(required=False, source="finance_approved_scheme")
    vatRate = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=0, max_value=100, required=False, source="vat_rate")
    kmSource = serializers.ChoiceField(choices=[c for c, _ in Client.KM_SOURCES], required=False, source="km_source")
    startDate = serializers.DateField(allow_null=True, required=False, source="start_date")
    termMonths = serializers.IntegerField(min_value=1, max_value=240, required=False, source="term_months")
    renewalMonths = serializers.IntegerField(min_value=0, max_value=120, required=False, source="renewal_months")
    noticeDays = serializers.IntegerField(min_value=0, max_value=365, required=False, source="notice_days")
    ipcMonth = serializers.IntegerField(min_value=1, max_value=12, required=False, source="ipc_month")
    cutoff = serializers.ChoiceField(choices=[c for c, _ in Client.CUTOFFS], required=False)
    invoiceDays = serializers.IntegerField(min_value=0, max_value=90, required=False, source="invoice_days")
    paymentDays = serializers.IntegerField(min_value=0, max_value=180, required=False, source="payment_days")
    suspensionDays = serializers.IntegerField(min_value=0, max_value=365, required=False, source="suspension_days")
    reinstallFee = serializers.DecimalField(max_digits=14, decimal_places=0, min_value=0, required=False, source="reinstall_fee")
    gpsPenalty = serializers.DecimalField(max_digits=14, decimal_places=0, min_value=0, required=False, source="gps_penalty")
    penaltyPct = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=0, max_value=100, required=False, source="penalty_pct")
    takeOrPayKm = serializers.IntegerField(min_value=0, required=False, source="take_or_pay_km")
    kmFrom = serializers.IntegerField(min_value=1, max_value=100000, required=False, source="km_from")
    kmTo = serializers.IntegerField(min_value=1, max_value=100000, required=False, source="km_to")
    kmStep = serializers.IntegerField(min_value=100, max_value=50000, required=False, source="km_step")
    maxKmPerDay = serializers.IntegerField(min_value=100, max_value=3000, required=False, source="max_km_per_day")
    deviationPct = serializers.IntegerField(min_value=5, max_value=500, required=False, source="deviation_pct")
    noSignalDays = serializers.IntegerField(min_value=0, max_value=31, required=False, source="no_signal_days")
    invoiceEmail = serializers.EmailField(allow_blank=True, required=False, source="invoice_email")
    poRequired = serializers.BooleanField(required=False, source="po_required")
    poNumber = serializers.CharField(max_length=60, allow_blank=True, required=False, source="po_number")
    costCenter = serializers.CharField(max_length=60, allow_blank=True, required=False, source="cost_center")
    withholdingPct = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=0, max_value=100, required=False, source="withholding_pct")
    icaPerMille = serializers.DecimalField(max_digits=6, decimal_places=3, min_value=0, max_value=100, required=False, source="ica_per_mille")
    vatWithholdingPct = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=0, max_value=100, required=False, source="vat_withholding_pct")
    invoiceNotes = serializers.CharField(allow_blank=True, required=False, source="invoice_notes")
    lines = LineSerializer(many=True, required=False)
    version = serializers.IntegerField(required=False)

    def validate_contacts(self, value):
        out = {}
        for role in CONTACT_ROLES:
            c = value.get(role) or {}
            out[role] = {k: str(c.get(k) or "")[:120] for k in CONTACT_KEYS}
        return out

    def validate(self, data):
        if "km_from" in data and "km_to" in data and data["km_from"] >= data["km_to"]:
            raise serializers.ValidationError({"kmTo": "El km final de la tabla debe ser mayor que el inicial."})
        return data


def client_data(c: Client) -> dict:
    out = {api: getattr(c, field) for api, field in CLIENT_FIELDS.items()}
    for k, v in out.items():
        if isinstance(v, Decimal):
            out[k] = num(v)
        elif hasattr(v, "isoformat"):
            out[k] = v.isoformat()
    return out


def line_data(x: TariffLine) -> dict:
    return {"id": x.pk, "label": x.label, "size": x.size, "kind": x.kind, "tires": x.tires, "kmPerMonth": x.km_per_month,
            "rates": {k: float(v) for k, v in x.rates.items()}}


def estimate_data(e: dict) -> dict:
    return {"tires": e["tires"], "tireKm": num(e["tireKm"]), "fleetAvgKm": num(e["fleetAvgKm"]), "tableRow": e["tableRow"],
            "takeOrPay": e["takeOrPay"], "takeOrPayKm": num(e["takeOrPayKm"]),
            "missingRates": e["missingRates"], "steps": e["steps"],
            **{k: E.pesos(e[k]) for k in ("subtotal", "software", "cpk", "vat", "total", "withholding", "ica", "vatWithholding", "net")}}


def client_summary(c: Client) -> dict:
    r = services.readiness(c)
    e = services.estimate(c)
    return {"id": c.pk, "name": c.name, "taxId": c.tax_id, "city": c.city, "status": c.status,
            "statusLabel": c.get_status_display(), "scheme": c.scheme, "kmSource": c.km_source,
            "tires": e["tires"], "estimatedTotal": E.pesos(e["total"]), "fleetAvgKm": num(e["fleetAvgKm"]),
            "readiness": {"ok": r["ok"], "total": r["total"], "ready": r["ready"]},
            "quoteNumber": c.quote.number if c.quote_id else "", "updatedAt": c.updated_at.isoformat()}


def client_detail(c: Client) -> dict:
    info = None
    if c.start_date:
        info = services.period_info(c, services.first_period(c))
    return {
        "id": c.pk, **client_data(c), "status": c.status, "statusLabel": c.get_status_display(), "version": c.version,
        "quote": {"id": c.quote_id, "number": c.quote.number} if c.quote_id else None,
        "salesRep": display_name(c.sales_rep), "billingStartedOn": c.billing_started_on.isoformat() if c.billing_started_on else None,
        "activatedBy": display_name(c.activated_by), "activatedAt": c.activated_at.isoformat() if c.activated_at else None,
        "lines": [line_data(x) for x in c.lines.all()], "vehicleCount": c.vehicles.count(),
        "fleetSyncedAt": c.fleet_synced_at.isoformat() if c.fleet_synced_at else None,
        "fleetProvider": services.fleet_provider_info(),
        "readiness": services.readiness(c), "estimate": estimate_data(services.estimate(c)),
        "firstPeriod": None if not info else {"period": info["period"], "from": info["from"].isoformat(), "to": info["to"].isoformat(),
                                              "issue": info["issue"].isoformat(), "due": info["due"].isoformat()},
        "updatedAt": c.updated_at.isoformat(), "updatedBy": display_name(c.updated_by),
    }


class VehicleInSerializer(serializers.Serializer):
    plate = serializers.CharField(max_length=20)
    type = serializers.CharField(max_length=40, allow_blank=True, default="", source="vehicle_type")
    tires = serializers.DictField(child=serializers.IntegerField(min_value=0, max_value=60), default=dict)


class VehiclesSerializer(serializers.Serializer):
    vehicles = VehicleInSerializer(many=True)
    version = serializers.IntegerField(required=False)
    # "lcc": the vehicles come from the Lorry Control Center preview (records the sync); "file" or "manual" otherwise.
    source = serializers.ChoiceField(choices=["lcc", "file", "manual"], required=False, default="manual")


class EventSerializer(serializers.ModelSerializer):
    user = serializers.SerializerMethodField()
    at = serializers.DateTimeField(source="created_at")
    period = serializers.CharField(source="preliquidation.period", default=None)

    class Meta:
        model = BillingEvent
        fields = ["id", "action", "message", "user", "at", "period"]

    def get_user(self, obj):
        return display_name(obj.user)


class ReadingChangeSerializer(serializers.Serializer):
    plate = serializers.CharField(max_length=20)
    action = serializers.ChoiceField(choices=[c for c, _ in KmReading.ACTIONS])
    reason = serializers.CharField(max_length=300, allow_blank=True, default="")
    adjustedKm = serializers.IntegerField(min_value=0, allow_null=True, required=False)


class ReadingsSerializer(serializers.Serializer):
    changes = ReadingChangeSerializer(many=True)
    version = serializers.IntegerField()


class BreakdownSendSerializer(serializers.Serializer):
    to = serializers.ListField(child=serializers.CharField(max_length=254), max_length=10)
    message = serializers.CharField(allow_blank=True, default="", max_length=1000)


class CommentSerializer(serializers.Serializer):
    comment = serializers.CharField(allow_blank=True, default="", max_length=500)
    version = serializers.IntegerField(required=False)


def reading_data(r: dict | None) -> dict | None:
    if not r:
        return None
    return {k: r.get(k) for k in ("km", "odometerStart", "odometerEnd", "days", "noSignalDays", "maxDayKm", "note",
                                  "action", "reason", "adjustedKm")}


def preliquidation_detail(p: Preliquidation, user=None) -> dict:
    c = p.client
    info = services.period_info(c, p.period)
    a = services.analysis(p)
    days = (p.date_to - p.date_from).days + 1
    rows = [{
        "plate": r["plate"], "type": r["type"], "tires": r["tires"], "km": r["km"],
        "kmPerDay": None if r["km"] is None or not days else r["km"] / days, "billableKm": num(r["billableKm"]),
        "expectedKm": num(r["expectedKm"]), "expectedSource": r["expectedSource"], "flags": r["flags"],
        "critical": r["critical"], "warning": r["warning"], "pending": r["pending"], "action": r["action"],
        "reading": reading_data(r["reading"]),
    } for r in a["rows"]]
    frozen = p.summary if p.status == "approved" else None
    live = {
        "lines": [{"id": x["id"], "label": x["label"], "tires": x["tires"], "tireKm": num(x["tireKm"]),
                   "measuredTireKm": num(x["measuredTireKm"]), "rate": num(x["rate"]), "subtotal": E.pesos(x["subtotal"])} for x in a["lines"]],
        "fleetTires": a["fleetTires"], "fleetTireKm": num(a["fleetTireKm"]), "fleetAvgKm": num(a["fleetAvgKm"]),
        "tableRow": a["tableRow"], "totalKm": num(a["totalKm"]), "vehicles": a["vehicles"], "billedVehicles": a["billedVehicles"],
        "takeOrPay": a["takeOrPay"], "takeOrPayKm": num(a["takeOrPayKm"]), "billedAvgKm": num(a["billedAvgKm"]),
        "softwareShare": num(a["softwareShare"]),
        **{k: E.pesos(a[k]) for k in ("subtotal", "software", "cpk", "vat", "total", "withholding", "ica", "vatWithholding", "net")},
    }
    return {
        "id": p.pk, "period": p.period, "status": p.status, "statusLabel": p.get_status_display(), "source": p.source,
        "editable": p.editable, "version": p.version,
        "client": {"id": c.pk, "name": c.name, "taxId": c.tax_id, "status": c.status, "scheme": c.scheme,
                   "vatRate": num(c.vat_rate), "withholdingPct": num(c.withholding_pct), "icaPerMille": num(c.ica_per_mille),
                   "vatWithholdingPct": num(c.vat_withholding_pct), "deviationPct": c.deviation_pct,
                   "maxKmPerDay": c.max_km_per_day, "noSignalDays": c.no_signal_days},
        "dates": {"from": p.date_from.isoformat(), "to": p.date_to.isoformat(), "days": days,
                  "issue": info["issue"].isoformat(), "due": info["due"].isoformat()},
        "load": p.load, "rows": rows,
        "outside": [{"plate": r["plate"], "km": r.get("km")} for r in a["outside"]],
        "count": a["count"], "missingRates": a["missingRates"], "checks": services.checks(p, a),
        "amounts": frozen or live, "frozen": frozen is not None,
        "submittedBy": display_name(p.submitted_by), "submittedAt": p.submitted_at.isoformat() if p.submitted_at else None,
        "approvedBy": display_name(p.approved_by), "approvedAt": p.approved_at.isoformat() if p.approved_at else None,
        "gpsAvailable": services.gps.provider() is not None,
        "canApprove": bool(user and user.has_perm("billing.approve_preliquidation")),
        "history": EventSerializer(p.events.select_related("user")[:50], many=True).data,
        "breakdown": _breakdown_info(p),
        "autoClose": _auto_close_info(p),
    }


def _auto_close_info(p: Preliquidation) -> dict | None:
    last = p.events.filter(action="auto_close").first()
    if not last:
        return None
    d = last.details or {}
    return {"at": last.created_at.isoformat(), "notes": d.get("notes", []), "todo": d.get("todo", [])}


def _breakdown_info(p: Preliquidation) -> dict:
    last = p.events.filter(action="breakdown_sent").select_related("user").first()
    return {"recipients": services.breakdown_recipients(p.client),
            "lastSent": None if not last else {"at": last.created_at.isoformat(), "user": display_name(last.user),
                                               "to": (last.details or {}).get("to", [])}}
