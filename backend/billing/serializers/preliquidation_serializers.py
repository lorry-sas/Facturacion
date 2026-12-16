"""Preliquidation, KmReading and Breakdown serializers (pure presentation, camelCase JSON)."""
from __future__ import annotations

from rest_framework import serializers

from quoting.serializers import display_name

from .. import engine
from ..models import KmReading
from .client_serializers import AMOUNT_KEYS, EventSerializer, num
from .mixins import EagerLoadingMixin

READING_KEYS = (
    "km",
    "odometerStart",
    "odometerEnd",
    "days",
    "noSignalDays",
    "maxDayKm",
    "note",
    "action",
    "reason",
    "adjustedKm",
)


class ReadingChangeSerializer(serializers.Serializer):
    plate = serializers.CharField(max_length=20)
    action = serializers.ChoiceField(choices=[code for code, _ in KmReading.ACTIONS])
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


class PreliquidationDetailSerializer(EagerLoadingMixin, serializers.BaseSerializer):
    """Pure presentation serializer (receives pre-assembled detail dict from preliquidation_service)."""

    select_related_fields = ("client", "submitted_by", "approved_by", "updated_by")
    prefetch_related_fields = ("readings", "client__lines", "client__vehicles")

    def to_representation(self, instance: dict) -> dict:
        return preliquidation_detail(instance)


def reading_data(reading: dict | None) -> dict | None:
    if not reading:
        return None
    return {key: reading.get(key) for key in READING_KEYS}


def _auto_close_info(last_event) -> dict | None:
    if not last_event:
        return None
    details = last_event.details or {}
    return {
        "at": last_event.created_at.isoformat(),
        "notes": details.get("notes", []),
        "todo": details.get("todo", []),
    }


def _breakdown_info(recipients: list[str], last_event) -> dict:
    return {
        "recipients": recipients,
        "lastSent": (
            None
            if not last_event
            else {
                "at": last_event.created_at.isoformat(),
                "user": display_name(last_event.user),
                "to": (last_event.details or {}).get("to", []),
            }
        ),
    }


def preliquidation_detail(data: dict) -> dict:
    preliquidation = data["preliquidation"]
    client = preliquidation.client
    info = data["period_info"]
    analysis_data = data["analysis"]
    days = data["days"]
    rows = [
        {
            "plate": row["plate"],
            "type": row["type"],
            "tires": row["tires"],
            "km": row["km"],
            "kmPerDay": None if row["km"] is None or not days else row["km"] / days,
            "billableKm": num(row["billableKm"]),
            "expectedKm": num(row["expectedKm"]),
            "expectedSource": row["expectedSource"],
            "flags": row["flags"],
            "critical": row["critical"],
            "warning": row["warning"],
            "pending": row["pending"],
            "action": row["action"],
            "reading": reading_data(row["reading"]),
        }
        for row in analysis_data["rows"]
    ]
    frozen = preliquidation.summary if preliquidation.status == "approved" else None
    live = {
        "lines": [
            {
                "id": line["id"],
                "label": line["label"],
                "tires": line["tires"],
                "tireKm": num(line["tireKm"]),
                "measuredTireKm": num(line["measuredTireKm"]),
                "rate": num(line["rate"]),
                "subtotal": engine.pesos(line["subtotal"]),
            }
            for line in analysis_data["lines"]
        ],
        "fleetTires": analysis_data["fleetTires"],
        "fleetTireKm": num(analysis_data["fleetTireKm"]),
        "fleetAvgKm": num(analysis_data["fleetAvgKm"]),
        "tableRow": analysis_data["tableRow"],
        "totalKm": num(analysis_data["totalKm"]),
        "vehicles": analysis_data["vehicles"],
        "billedVehicles": analysis_data["billedVehicles"],
        "takeOrPay": analysis_data["takeOrPay"],
        "takeOrPayKm": num(analysis_data["takeOrPayKm"]),
        "billedAvgKm": num(analysis_data["billedAvgKm"]),
        "softwareShare": num(analysis_data["softwareShare"]),
        **{key: engine.pesos(analysis_data[key]) for key in AMOUNT_KEYS},
    }
    return {
        "id": preliquidation.pk,
        "period": preliquidation.period,
        "status": preliquidation.status,
        "statusLabel": preliquidation.get_status_display(),
        "source": preliquidation.source,
        "editable": preliquidation.editable,
        "version": preliquidation.version,
        "client": {
            "id": client.pk,
            "name": client.name,
            "taxId": client.tax_id,
            "status": client.status,
            "scheme": client.scheme,
            "vatRate": num(client.vat_rate),
            "withholdingPct": num(client.withholding_pct),
            "icaPerMille": num(client.ica_per_mille),
            "vatWithholdingPct": num(client.vat_withholding_pct),
            "deviationPct": client.deviation_pct,
            "maxKmPerDay": client.max_km_per_day,
            "noSignalDays": client.no_signal_days,
        },
        "dates": {
            "from": preliquidation.date_from.isoformat(),
            "to": preliquidation.date_to.isoformat(),
            "days": days,
            "issue": info["issue"].isoformat(),
            "due": info["due"].isoformat(),
        },
        "load": preliquidation.load,
        "rows": rows,
        "outside": [
            {"plate": row["plate"], "km": row.get("km")} for row in analysis_data["outside"]
        ],
        "count": analysis_data["count"],
        "missingRates": analysis_data["missingRates"],
        "checks": data["checks"],
        "amounts": frozen or live,
        "frozen": frozen is not None,
        "submittedBy": display_name(preliquidation.submitted_by),
        "submittedAt": (
            preliquidation.submitted_at.isoformat() if preliquidation.submitted_at else None
        ),
        "approvedBy": display_name(preliquidation.approved_by),
        "approvedAt": (
            preliquidation.approved_at.isoformat() if preliquidation.approved_at else None
        ),
        "gpsAvailable": data["gps_available"],
        "canApprove": data["can_approve"],
        "history": EventSerializer(data["history"], many=True).data,
        "breakdown": _breakdown_info(data["breakdown_recipients"], data["last_breakdown_event"]),
        "autoClose": _auto_close_info(data["last_auto_close_event"]),
    }
