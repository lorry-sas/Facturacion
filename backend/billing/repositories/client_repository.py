"""Data access for Client, TariffLine, Vehicle and accepted Quotes."""
from __future__ import annotations

from django.db.models import Q, QuerySet

from quoting.models import Quote

from ..models import Client, TariffLine, Vehicle


class ClientRepository:
    model = Client.objects
    line_model = TariffLine.objects
    vehicle_model = Vehicle.objects
    quote_model = Quote.objects

    @classmethod
    def base_queryset(cls) -> QuerySet[Client]:
        return cls.model.select_related("quote", "sales_rep", "activated_by", "updated_by").prefetch_related(
            "lines", "vehicles"
        )

    @classmethod
    def list_filtered(cls, *, query: str = "", status: str | None = None) -> QuerySet[Client]:
        qs = cls.model.select_related("quote").prefetch_related("lines", "vehicles")
        if query:
            qs = qs.filter(Q(name__icontains=query) | Q(tax_id__icontains=query) | Q(city__icontains=query))
        if status:
            qs = qs.filter(status=status)
        return qs

    @classmethod
    def list_non_terminated(cls) -> QuerySet[Client]:
        return cls.model.exclude(status="terminated").prefetch_related("lines", "vehicles")

    @classmethod
    def list_active(cls, *, client_id: int | None = None) -> QuerySet[Client]:
        qs = cls.model.filter(status="active").prefetch_related("lines", "vehicles")
        if client_id:
            qs = qs.filter(pk=client_id)
        return qs.order_by("name")

    @classmethod
    def list_syncable_for_fleet(cls, *, client_id: int | None = None) -> QuerySet[Client]:
        qs = (
            cls.model.filter(status__in=["draft", "review", "active"])
            .exclude(lines=None)
            .distinct()
            .prefetch_related("lines", "vehicles")
        )
        if client_id:
            qs = qs.filter(pk=client_id)
        return qs.order_by("name")

    @classmethod
    def get_locked(cls, pk: int) -> Client:
        """Must be called inside ``transaction.atomic()``."""
        return cls.model.select_for_update().get(pk=pk)

    @classmethod
    def exists_tax_id(cls, tax_id: str, *, exclude_pk: int | None = None) -> bool:
        qs = cls.model.filter(tax_id=tax_id)
        if exclude_pk is not None:
            qs = qs.exclude(pk=exclude_pk)
        return qs.exists()

    @classmethod
    def exists_for_quote(cls, quote: Quote) -> bool:
        return cls.model.filter(quote=quote).exists()

    @classmethod
    def accepted_quotes_without_client(cls) -> QuerySet[Quote]:
        return (
            cls.quote_model.filter(acceptance__isnull=False, billing_client__isnull=True)
            .select_related("acceptance")
            .order_by("-acceptance__accepted_at")
        )

    @classmethod
    def replace_lines(cls, client: Client, lines_payload: list[dict]) -> list[int]:
        keep: list[int] = []
        for values in lines_payload:
            line_id = values.pop("id", None)
            line = client.lines.filter(pk=line_id).first() if line_id else None
            if line:
                for k, v in values.items():
                    setattr(line, k, v)
                line.save()
            else:
                line = cls.line_model.create(client=client, **values)
            keep.append(line.pk)
        client.lines.exclude(pk__in=keep).delete()
        valid = {str(k) for k in keep}
        for v in client.vehicles.all():
            tires = {k: n for k, n in v.tires.items() if k in valid}
            if tires != v.tires:
                v.tires = tires
                v.save(update_fields=["tires"])
        return keep

    @classmethod
    def replace_vehicles(cls, client: Client, clean_vehicles: list[tuple[str, str, dict[str, int]]]) -> int:
        existing = {v.plate: v for v in client.vehicles.all()}
        for plate, vehicle_type, tires in clean_vehicles:
            if plate in existing:
                v = existing.pop(plate)
                if v.vehicle_type != vehicle_type or v.tires != tires:
                    v.vehicle_type, v.tires = vehicle_type, tires
                    v.save(update_fields=["vehicle_type", "tires"])
            else:
                cls.vehicle_model.create(client=client, plate=plate, vehicle_type=vehicle_type, tires=tires)
        removed = len(existing)
        if existing:
            cls.vehicle_model.filter(pk__in=[v.pk for v in existing.values()]).delete()
        return removed

    @classmethod
    def list_plates(cls, client: Client) -> list[str]:
        return list(client.vehicles.values_list("plate", flat=True))
