"""Module settings, overridable from ``settings.BILLING`` in the host project."""
from django.conf import settings

DEFAULTS = {
    # Dotted path of the class that brings the km of each vehicle from the GPS platform (see billing/gps.py).
    # None: the "bring km from GPS" action is unavailable and GPS clients upload the platform's report instead.
    "GPS_PROVIDER": None,
    # The person who submits a preliquidation cannot approve it.
    # Dotted path of the class that brings each client's vehicles and tires from Lorry Control Center (see
    # billing/fleet.py). None: the fleet is kept by hand or with the fleet file.
    "FLEET_PROVIDER": None,
    # Connection of billing.fleet.LorryControlCenterProvider.
    "LORRY_CONTROL_CENTER": {"BASE_URL": "", "TOKEN": "", "AUTH_SCHEME": "Token", "TIMEOUT": 20},
    "SEPARATE_APPROVER": True,
    # Invoice breakdown e-mailed to the client: copy to (e.g. the billing mailbox) and reply-to address.
    "BREAKDOWN_CC": [],
    "BREAKDOWN_REPLY_TO": "",
    "MAX_UPLOAD_MB": 5,
}


def setting(name: str):
    return getattr(settings, "BILLING", {}).get(name, DEFAULTS[name])
