"""Module settings, overridable from ``settings.BILLING`` in the host project."""
from django.conf import settings

DEFAULTS = {
    # Dotted path of the class that brings the km of each vehicle from the GPS platform (see billing/gps.py).
    # None: the "bring km from GPS" action is unavailable and GPS clients upload the platform's report instead.
    "GPS_PROVIDER": None,
    # The person who submits a preliquidation cannot approve it.
    "SEPARATE_APPROVER": True,
    "MAX_UPLOAD_MB": 5,
}


def setting(name: str):
    return getattr(settings, "BILLING", {}).get(name, DEFAULTS[name])
