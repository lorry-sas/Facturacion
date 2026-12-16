"""Module settings, overridable from ``settings.BILLING`` in the host project."""
from django.conf import settings

DEFAULTS = {
    # Dotted path of the class that brings the km of each vehicle from the GPS platform (see billing/gps.py).
    # None: the "bring km from GPS" action is unavailable and GPS clients upload the platform's report instead.
    "GPS_PROVIDER": None,
    # Dotted path of the class that brings each client's vehicles and tires from Lorry Control Center (see
    # billing/fleet.py). None: the fleet is kept by hand or with the fleet file.
    "FLEET_PROVIDER": None,
    # Connection of billing.fleet.LorryControlCenterProvider.
    "LORRY_CONTROL_CENTER": {"BASE_URL": "", "TOKEN": "", "AUTH_SCHEME": "Token", "TIMEOUT": 20},
    # The person who submits a preliquidation cannot approve it.
    "SEPARATE_APPROVER": True,
    # Monthly close (billing/closing.py, command close_periods): days after each client's cutoff before its
    # preliquidation is opened and its km brought (GPS data of the last day may arrive late); who gets the run's
    # summary by e-mail; and the address of the preliquidation screen, for links in that summary.
    "CLOSE_DELAY_DAYS": 1,
    "CLOSE_NOTIFY": [],
    "CLOSE_APP_URL": "",
    # Invoice breakdown e-mailed to the client: copy to (e.g. the billing mailbox) and reply-to address.
    "BREAKDOWN_CC": [],
    "BREAKDOWN_REPLY_TO": "",
    "MAX_UPLOAD_MB": 5,
}


def setting(name: str):
    return getattr(settings, "BILLING", {}).get(name, DEFAULTS[name])
