"""Shared HTTP helpers for billing views."""
from __future__ import annotations

from django.http import HttpResponse
from rest_framework import status
from rest_framework.response import Response

from ..conf import setting
from ..services import BusinessError


def business_error_response(exc: BusinessError) -> Response:
    return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)


def csv_response(content: bytes, filename: str) -> HttpResponse:
    response = HttpResponse(content, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def safe_filename(name: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in " -_" else " " for ch in name).strip()
    return cleaned[:60] or "cliente"


def read_uploaded_file(request) -> tuple[str, bytes]:
    uploaded_file = request.FILES.get("file")
    if not uploaded_file:
        raise BusinessError("Adjunta el archivo.")
    max_mb = setting("MAX_UPLOAD_MB")
    if uploaded_file.size > max_mb * 1024 * 1024:
        raise BusinessError(f"El archivo supera {max_mb} MB.")
    return uploaded_file.name, uploaded_file.read()
