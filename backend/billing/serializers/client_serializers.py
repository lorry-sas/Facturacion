"""Client, TariffLine, Vehicle and BillingEvent serializers (camelCase JSON contract)."""
from __future__ import annotations

from decimal import Decimal

from rest_framework import serializers

from quoting.serializers import display_name

from .. import engine
from ..models import BillingEvent, Client, TariffLine
from .mixins import EagerLoadingMixin

CLIENT_FIELDS = {
    "name": "name",
    "taxId": "tax_id",
    "lccClientId": "lcc_client_id",
    "city": "city",
    "address": "address",
    "sector": "sector",
    "contractSignedOn": "contract_signed_on",
    "contacts": "contacts",
    "scheme": "scheme",
    "softwarePct": "software_pct",
    "financeApprovedScheme": "finance_approved_scheme",
    "vatRate": "vat_rate",
    "kmSource": "km_source",
    "startDate": "start_date",
    "termMonths": "term_months",
    "renewalMonths": "renewal_months",
    "noticeDays": "notice_days",
    "ipcMonth": "ipc_month",
    "cutoff": "cutoff",
    "invoiceDays": "invoice_days",
    "paymentDays": "payment_days",
    "suspensionDays": "suspension_days",
    "reinstallFee": "reinstall_fee",
    "gpsPenalty": "gps_penalty",
    "penaltyPct": "penalty_pct",
    "takeOrPayKm": "take_or_pay_km",
    "kmFrom": "km_from",
    "kmTo": "km_to",
    "kmStep": "km_step",
    "maxKmPerDay": "max_km_per_day",
    "deviationPct": "deviation_pct",
    "noSignalDays": "no_signal_days",
    "invoiceEmail": "invoice_email",
    "poRequired": "po_required",
    "poNumber": "po_number",
    "costCenter": "cost_center",
    "withholdingPct": "withholding_pct",
    "icaPerMille": "ica_per_mille",
    "vatWithholdingPct": "vat_withholding_pct",
    "invoiceNotes": "invoice_notes",
}
CONTACT_ROLES = ("operations", "billing", "collections")
CONTACT_KEYS = ("name", "title", "phone", "email")
AMOUNT_KEYS = (
    "subtotal",
    "software",
    "cpk",
    "vat",
    "total",
    "withholding",
    "ica",
    "vatWithholding",
    "net",
)


def num(value):
    """Decimal -> float for JSON responses (amounts are displayed, never recomputed, by UI)."""
    if value is None:
        return None
    return float(value) if isinstance(value, Decimal) else value


class LineSerializer(serializers.Serializer):
    id = serializers.IntegerField(required=False, allow_null=True)
    size = serializers.CharField(max_length=40, allow_blank=True, default="")
    kind = serializers.ChoiceField(choices=["original", "retread", ""], default="")
    tires = serializers.IntegerField(min_value=0, max_value=100000, default=0)
    kmPerMonth = serializers.IntegerField(
        min_value=0, max_value=100000, default=0, source="km_per_month"
    )
    rates = serializers.DictField(
        child=serializers.DecimalField(
            max_digits=12, decimal_places=4, min_value=0, allow_null=True
        ),
        default=dict,
    )

    def validate_rates(self, value):
        for step_key in value:
            if not str(step_key).isdigit():
                raise serializers.ValidationError("Las filas de la tabla son kilómetros enteros.")
        return value


class ClientWriteSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    taxId = serializers.CharField(max_length=20, source="tax_id")
    lccClientId = serializers.CharField(
        max_length=40, allow_blank=True, required=False, source="lcc_client_id"
    )
    city = serializers.CharField(max_length=80, allow_blank=True, required=False)
    address = serializers.CharField(max_length=200, allow_blank=True, required=False)
    sector = serializers.CharField(max_length=40, allow_blank=True, required=False)
    contractSignedOn = serializers.DateField(
        allow_null=True, required=False, source="contract_signed_on"
    )
    contacts = serializers.DictField(required=False)
    scheme = serializers.ChoiceField(choices=[code for code, _ in Client.SCHEMES], required=False)
    softwarePct = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=0,
        max_value=100,
        required=False,
        source="software_pct",
    )
    financeApprovedScheme = serializers.BooleanField(
        required=False, source="finance_approved_scheme"
    )
    vatRate = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=0,
        max_value=100,
        required=False,
        source="vat_rate",
    )
    kmSource = serializers.ChoiceField(
        choices=[code for code, _ in Client.KM_SOURCES], required=False, source="km_source"
    )
    startDate = serializers.DateField(allow_null=True, required=False, source="start_date")
    termMonths = serializers.IntegerField(
        min_value=1, max_value=240, required=False, source="term_months"
    )
    renewalMonths = serializers.IntegerField(
        min_value=0, max_value=120, required=False, source="renewal_months"
    )
    noticeDays = serializers.IntegerField(
        min_value=0, max_value=365, required=False, source="notice_days"
    )
    ipcMonth = serializers.IntegerField(
        min_value=1, max_value=12, required=False, source="ipc_month"
    )
    cutoff = serializers.ChoiceField(choices=[code for code, _ in Client.CUTOFFS], required=False)
    invoiceDays = serializers.IntegerField(
        min_value=0, max_value=90, required=False, source="invoice_days"
    )
    paymentDays = serializers.IntegerField(
        min_value=0, max_value=180, required=False, source="payment_days"
    )
    suspensionDays = serializers.IntegerField(
        min_value=0, max_value=365, required=False, source="suspension_days"
    )
    reinstallFee = serializers.DecimalField(
        max_digits=14, decimal_places=0, min_value=0, required=False, source="reinstall_fee"
    )
    gpsPenalty = serializers.DecimalField(
        max_digits=14, decimal_places=0, min_value=0, required=False, source="gps_penalty"
    )
    penaltyPct = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=0,
        max_value=100,
        required=False,
        source="penalty_pct",
    )
    takeOrPayKm = serializers.IntegerField(min_value=0, required=False, source="take_or_pay_km")
    kmFrom = serializers.IntegerField(
        min_value=1, max_value=100000, required=False, source="km_from"
    )
    kmTo = serializers.IntegerField(min_value=1, max_value=100000, required=False, source="km_to")
    kmStep = serializers.IntegerField(
        min_value=100, max_value=50000, required=False, source="km_step"
    )
    maxKmPerDay = serializers.IntegerField(
        min_value=100, max_value=3000, required=False, source="max_km_per_day"
    )
    deviationPct = serializers.IntegerField(
        min_value=5, max_value=500, required=False, source="deviation_pct"
    )
    noSignalDays = serializers.IntegerField(
        min_value=0, max_value=31, required=False, source="no_signal_days"
    )
    invoiceEmail = serializers.EmailField(
        allow_blank=True, required=False, source="invoice_email"
    )
    poRequired = serializers.BooleanField(required=False, source="po_required")
    poNumber = serializers.CharField(
        max_length=60, allow_blank=True, required=False, source="po_number"
    )
    costCenter = serializers.CharField(
        max_length=60, allow_blank=True, required=False, source="cost_center"
    )
    withholdingPct = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=0,
        max_value=100,
        required=False,
        source="withholding_pct",
    )
    icaPerMille = serializers.DecimalField(
        max_digits=6,
        decimal_places=3,
        min_value=0,
        max_value=100,
        required=False,
        source="ica_per_mille",
    )
    vatWithholdingPct = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=0,
        max_value=100,
        required=False,
        source="vat_withholding_pct",
    )
    invoiceNotes = serializers.CharField(allow_blank=True, required=False, source="invoice_notes")
    lines = LineSerializer(many=True, required=False)
    version = serializers.IntegerField(required=False)

    def validate_contacts(self, value):
        normalized = {}
        for role in CONTACT_ROLES:
            contact = value.get(role) or {}
            normalized[role] = {key: str(contact.get(key) or "")[:120] for key in CONTACT_KEYS}
        return normalized

    def validate(self, data):
        if "km_from" in data and "km_to" in data and data["km_from"] >= data["km_to"]:
            raise serializers.ValidationError(
                {"kmTo": "El km final de la tabla debe ser mayor que el inicial."}
            )
        return data


class VehicleInSerializer(serializers.Serializer):
    plate = serializers.CharField(max_length=20)
    type = serializers.CharField(
        max_length=40, allow_blank=True, default="", source="vehicle_type"
    )
    tires = serializers.DictField(
        child=serializers.IntegerField(min_value=0, max_value=60), default=dict
    )


class VehiclesSerializer(serializers.Serializer):
    vehicles = VehicleInSerializer(many=True)
    version = serializers.IntegerField(required=False)
    source = serializers.ChoiceField(
        choices=["lcc", "file", "manual"], required=False, default="manual"
    )


class EventSerializer(EagerLoadingMixin, serializers.ModelSerializer):
    select_related_fields = ("user", "preliquidation")

    user = serializers.SerializerMethodField()
    at = serializers.DateTimeField(source="created_at")
    period = serializers.CharField(source="preliquidation.period", default=None)

    class Meta:
        model = BillingEvent
        fields = ["id", "action", "message", "user", "at", "period"]

    def get_user(self, obj):
        return display_name(obj.user)


class ClientListSerializer(EagerLoadingMixin, serializers.BaseSerializer):
    """Pure presentation serializer for client listings (receives pre-computed summary dict)."""

    select_related_fields = ("quote",)
    prefetch_related_fields = ("lines", "vehicles")

    def to_representation(self, instance: dict) -> dict:
        return client_summary(instance)


class ClientDetailSerializer(EagerLoadingMixin, serializers.BaseSerializer):
    """Pure presentation serializer for a single client (receives pre-computed detail dict)."""

    select_related_fields = ("quote", "sales_rep", "activated_by", "updated_by")
    prefetch_related_fields = ("lines", "vehicles")

    def to_representation(self, instance: dict) -> dict:
        return client_detail(instance)


def client_data(client: Client) -> dict:
    payload = {api_key: getattr(client, field) for api_key, field in CLIENT_FIELDS.items()}
    for key, value in payload.items():
        if isinstance(value, Decimal):
            payload[key] = num(value)
        elif hasattr(value, "isoformat"):
            payload[key] = value.isoformat()
    return payload


def line_data(line: TariffLine) -> dict:
    return {
        "id": line.pk,
        "label": line.label,
        "size": line.size,
        "kind": line.kind,
        "tires": line.tires,
        "kmPerMonth": line.km_per_month,
        "rates": {step: float(rate) for step, rate in line.rates.items()},
    }


def estimate_data(estimate: dict) -> dict:
    return {
        "tires": estimate["tires"],
        "tireKm": num(estimate["tireKm"]),
        "fleetAvgKm": num(estimate["fleetAvgKm"]),
        "tableRow": estimate["tableRow"],
        "takeOrPay": estimate["takeOrPay"],
        "takeOrPayKm": num(estimate["takeOrPayKm"]),
        "missingRates": estimate["missingRates"],
        "steps": estimate["steps"],
        **{key: engine.pesos(estimate[key]) for key in AMOUNT_KEYS},
    }


def client_summary(data: dict) -> dict:
    client = data["client"]
    readiness = data["readiness"]
    estimate = data["estimate"]
    return {
        "id": client.pk,
        "name": client.name,
        "taxId": client.tax_id,
        "city": client.city,
        "status": client.status,
        "statusLabel": client.get_status_display(),
        "scheme": client.scheme,
        "kmSource": client.km_source,
        "tires": estimate["tires"],
        "estimatedTotal": engine.pesos(estimate["total"]),
        "fleetAvgKm": num(estimate["fleetAvgKm"]),
        "readiness": {
            "ok": readiness["ok"],
            "total": readiness["total"],
            "ready": readiness["ready"],
        },
        "quoteNumber": client.quote.number if client.quote_id else "",
        "updatedAt": client.updated_at.isoformat(),
    }


def client_detail(data: dict) -> dict:
    client = data["client"]
    first_info = data["first_period"]
    return {
        "id": client.pk,
        **client_data(client),
        "status": client.status,
        "statusLabel": client.get_status_display(),
        "version": client.version,
        "quote": {"id": client.quote_id, "number": client.quote.number} if client.quote_id else None,
        "salesRep": display_name(client.sales_rep),
        "billingStartedOn": (
            client.billing_started_on.isoformat() if client.billing_started_on else None
        ),
        "activatedBy": display_name(client.activated_by),
        "activatedAt": client.activated_at.isoformat() if client.activated_at else None,
        "lines": [line_data(line) for line in client.lines.all()],
        "vehicleCount": len(client.vehicles.all()),
        "fleetSyncedAt": client.fleet_synced_at.isoformat() if client.fleet_synced_at else None,
        "fleetProvider": data["fleet_provider"],
        "readiness": data["readiness"],
        "estimate": estimate_data(data["estimate"]),
        "firstPeriod": (
            None
            if not first_info
            else {
                "period": first_info["period"],
                "from": first_info["from"].isoformat(),
                "to": first_info["to"].isoformat(),
                "issue": first_info["issue"].isoformat(),
                "due": first_info["due"].isoformat(),
            }
        ),
        "updatedAt": client.updated_at.isoformat(),
        "updatedBy": display_name(client.updated_by),
    }
