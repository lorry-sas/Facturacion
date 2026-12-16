"""Serializer mixins for N+1 prevention via eager loading."""
from __future__ import annotations

from django.db.models import QuerySet


class EagerLoadingMixin:
    """Declares ``select_related_fields`` and ``prefetch_related_fields`` on serializers and exposes
    ``setup_eager_loading(queryset)`` to be called by ViewSets before serialization."""

    select_related_fields: tuple[str, ...] = ()
    prefetch_related_fields: tuple[str, ...] = ()

    @classmethod
    def setup_eager_loading(cls, queryset: QuerySet) -> QuerySet:
        if cls.select_related_fields:
            queryset = queryset.select_related(*cls.select_related_fields)
        if cls.prefetch_related_fields:
            queryset = queryset.prefetch_related(*cls.prefetch_related_fields)
        return queryset
