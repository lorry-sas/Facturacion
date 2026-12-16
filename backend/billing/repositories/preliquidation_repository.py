"""Data access for Preliquidation and KmReading."""
from __future__ import annotations

from django.db.models import QuerySet

from ..models import Client, KmReading, Preliquidation


class PreliquidationRepository:
    model = Preliquidation.objects
    reading_model = KmReading.objects

    @classmethod
    def base_queryset(cls) -> QuerySet[Preliquidation]:
        return cls.model.select_related(
            "client", "submitted_by", "approved_by", "updated_by"
        ).prefetch_related("readings", "client__lines", "client__vehicles")

    @classmethod
    def get_locked(cls, pk: int) -> Preliquidation:
        """Must be called inside ``transaction.atomic()``."""
        return cls.model.select_related("client").select_for_update().get(pk=pk)

    @classmethod
    def get_by_client_and_period(cls, client: Client, period: str) -> Preliquidation | None:
        return cls.model.filter(client=client, period=period).prefetch_related("readings").first()

    @classmethod
    def list_for_period(cls, period: str) -> dict[int, Preliquidation]:
        qs = (
            cls.model.filter(period=period)
            .select_related("client")
            .prefetch_related("readings", "client__lines", "client__vehicles")
        )
        return {p.client_id: p for p in qs}

    @classmethod
    def recent_approved_before(cls, client: Client, period: str, limit: int = 3) -> list[Preliquidation]:
        return list(
            cls.model.filter(client=client, status="approved", period__lt=period)
            .prefetch_related("readings")
            .order_by("-period")[:limit]
        )

    @classmethod
    def create(
        cls,
        *,
        client: Client,
        period: str,
        source: str,
        date_from,
        date_to,
        user,
    ) -> Preliquidation:
        return cls.model.create(
            client=client,
            period=period,
            source=source,
            date_from=date_from,
            date_to=date_to,
            created_by=user,
            updated_by=user,
        )

    @classmethod
    def replace_readings(cls, preliquidation: Preliquidation, readings_objects: list[KmReading]) -> None:
        preliquidation.readings.all().delete()
        if readings_objects:
            cls.reading_model.bulk_create(readings_objects)

    @classmethod
    def readings_by_plate(cls, preliquidation: Preliquidation) -> dict[str, KmReading]:
        return {r.plate: r for r in preliquidation.readings.all()}
