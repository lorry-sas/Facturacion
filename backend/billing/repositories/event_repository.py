"""Data access for append-only BillingEvent history and IntegrationEvent outbox."""
from __future__ import annotations

from django.db.models import QuerySet

from quoting.models import IntegrationEvent

from ..models import BillingEvent, Client, Preliquidation


class EventRepository:
    model = BillingEvent.objects
    outbox_model = IntegrationEvent.objects

    @classmethod
    def record(
        cls,
        client: Client,
        action: str,
        message: str,
        user=None,
        preliquidation: Preliquidation | None = None,
        details: dict | None = None,
    ) -> BillingEvent:
        return cls.model.create(
            client=client,
            preliquidation=preliquidation,
            action=action,
            message=message[:300],
            user=user,
            details=details or {},
        )

    @classmethod
    def client_history(cls, client: Client, limit: int = 200) -> QuerySet[BillingEvent]:
        return client.events.select_related("user", "preliquidation")[:limit]

    @classmethod
    def preliquidation_history(cls, preliquidation: Preliquidation, limit: int = 50) -> QuerySet[BillingEvent]:
        return preliquidation.events.select_related("user")[:limit]

    @classmethod
    def latest_for_preliquidation(cls, preliquidation: Preliquidation, action: str) -> BillingEvent | None:
        return preliquidation.events.filter(action=action).select_related("user").first()

    @classmethod
    def has_preliquidation_action(cls, preliquidation: Preliquidation, action: str) -> bool:
        return preliquidation.events.filter(action=action).exists()

    @classmethod
    def create_outbox_event(cls, *, event_type: str, version: int, payload: dict) -> IntegrationEvent:
        event = IntegrationEvent(event_type=event_type, version=version, payload=payload)
        event.payload["eventId"] = str(event.event_id)
        event.save()
        return event
