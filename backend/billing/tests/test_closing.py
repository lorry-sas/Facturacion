"""Monthly close: each client's preliquidation is opened after its cutoff, with fleet and km already brought."""
import datetime as dt

from django.core import mail
from django.core.management import call_command
from django.test import override_settings

from billing.integrations import lcc as fleet
from billing.models import BillingEvent, Client, Preliquidation
from billing.services import closing_service as closing

from .test_api import API, Base

AUTO = {
    "GPS_PROVIDER": "billing.integrations.gps.SimulatedProvider",
    "FLEET_PROVIDER": "billing.integrations.lcc.SimulatedFleetProvider",
    "CLOSE_NOTIFY": ["finanzas@lorry.la"],
    "CLOSE_APP_URL": "https://app.lorry.la/billing/",
}
DEC_2 = dt.date(2026, 12, 2)


class BrokenFleet(fleet.FleetProvider):
    name = "Lorry Control Center"

    def fetch(self, client):
        raise fleet.FleetError("Lorry Control Center no respondió.")


class LastClosedPeriod(Base):
    def test_waits_for_the_cutoff_plus_the_delay(self):
        end = Client(cutoff="end")
        self.assertEqual(closing.last_closed_period(end, dt.date(2026, 11, 30)), "2026-10")
        self.assertEqual(closing.last_closed_period(end, dt.date(2026, 12, 1)), "2026-11")
        self.assertEqual(closing.last_closed_period(end, dt.date(2027, 1, 1)), "2026-12")
        day25 = Client(cutoff="25")
        self.assertEqual(closing.last_closed_period(day25, dt.date(2026, 12, 25)), "2026-11")
        self.assertEqual(closing.last_closed_period(day25, dt.date(2026, 12, 26)), "2026-12")
        self.assertEqual(closing.last_closed_period(day25, dt.date(2026, 12, 28), delay=3), "2026-12")
        self.assertEqual(closing.last_closed_period(day25, dt.date(2026, 12, 27), delay=3), "2026-11")


@override_settings(BILLING=AUTO)
class MonthlyClose(Base):
    def test_gps_client_gets_fleet_and_km_and_is_left_for_review(self):
        c = self.active_client(kmSource="gps")
        [r] = closing.close_periods(today=DEC_2)
        self.assertEqual((r["status"], r["period"]), ("opened", "2026-11"))
        p = Preliquidation.objects.get(client_id=c["id"], period="2026-11")
        self.assertEqual(p.status, "draft")  # a person reviews and submits it
        self.assertTrue(p.readings.exists())
        self.assertTrue(Client.objects.get(pk=c["id"]).fleet_synced_at)
        self.assertTrue(any(n.startswith("Flota de Lorry Control Center") for n in r["notes"]))
        self.assertTrue(any(n.startswith("Km del GPS") for n in r["notes"]))
        d = self.ops.get(f"{API}/preliquidations/{p.pk}/").json()
        self.assertEqual(d["autoClose"]["notes"], r["notes"])
        self.assertIn("Cierre automático de Noviembre 2026", d["history"][0]["message"])
        # Running it again the same day or the next ones changes nothing.
        [again] = closing.close_periods(today=DEC_2 + dt.timedelta(days=1))
        self.assertEqual(again["status"], "skipped")
        self.assertEqual(BillingEvent.objects.filter(action="auto_close").count(), 1)

    def test_manual_client_is_opened_waiting_for_the_km_file(self):
        c = self.active_client(kmSource="manual")
        [r] = closing.close_periods(today=DEC_2)
        self.assertEqual(r["status"], "opened")
        self.assertIn("Cargar el archivo de km del mes (el cliente reporta km por archivo).", r["todo"])
        self.assertFalse(Preliquidation.objects.get(client_id=c["id"]).readings.exists())

    def test_never_replaces_what_a_person_did(self):
        c = self.active_client(kmSource="gps")
        p = self.open(c)
        self.upload(p, "placa;km_recorridos\nTRK100;4000\n")
        [r] = closing.close_periods(today=DEC_2)
        self.assertEqual(r["status"], "skipped")
        self.assertEqual(Preliquidation.objects.get(pk=p["id"]).readings.count(), 1)
        p2 = self.open(c, "2026-10")
        Preliquidation.objects.filter(pk=p2["id"]).update(status="review")
        [r] = closing.close_periods(today=dt.date(2026, 11, 2))
        self.assertEqual(r["status"], "skipped")

    def test_open_draft_without_km_is_completed(self):
        c = self.active_client(kmSource="gps")
        self.open(c)
        [r] = closing.close_periods(today=DEC_2)
        self.assertEqual(r["status"], "updated")
        self.assertTrue(Preliquidation.objects.get(client_id=c["id"]).readings.exists())

    def test_before_billing_starts_nothing_is_opened(self):
        self.active_client(kmSource="gps")
        [r] = closing.close_periods(today=dt.date(2026, 9, 15))  # last closed month is August; it starts in September
        self.assertEqual(r["status"], "skipped")
        self.assertFalse(Preliquidation.objects.exists())

    def test_summary_email_to_finance_with_links(self):
        self.active_client(kmSource="manual")
        closing.close_periods(today=DEC_2)
        [m] = mail.outbox
        self.assertEqual(m.to, ["finanzas@lorry.la"])
        self.assertIn("1 preliquidaciones", m.subject)
        p = Preliquidation.objects.get()
        self.assertIn(f"https://app.lorry.la/billing/{p.pk}", m.body)
        self.assertIn("• Cargar el archivo de km", m.body)
        mail.outbox.clear()
        closing.close_periods(today=DEC_2 + dt.timedelta(days=1))  # the km file is still missing, but it was already told
        self.assertEqual(BillingEvent.objects.filter(action="auto_close").count(), 1)
        self.assertEqual(mail.outbox, [])

    def test_dry_run_does_nothing(self):
        self.active_client(kmSource="gps")
        call_command("close_periods", "--dry-run", "--date", "2026-12-02", stdout=open("NUL" if __import__("os").name == "nt" else "/dev/null", "w"))
        self.assertFalse(Preliquidation.objects.exists())
        self.assertEqual(mail.outbox, [])

    @override_settings(BILLING={**AUTO, "FLEET_PROVIDER": "billing.tests.test_closing.BrokenFleet"})
    def test_fleet_failure_keeps_the_saved_fleet_and_goes_on(self):
        self.active_client(kmSource="gps")
        [r] = closing.close_periods(today=DEC_2)
        self.assertEqual(r["status"], "opened")
        self.assertTrue(any("No se pudo traer la flota" in t and "flota guardada" in t for t in r["todo"]))
        self.assertTrue(any(n.startswith("Km del GPS: 10 placas") for n in r["notes"]))

    def test_suspended_clients_are_left_out(self):
        c = self.active_client(kmSource="gps")
        Client.objects.filter(pk=c["id"]).update(status="suspended")
        self.assertEqual(closing.close_periods(today=DEC_2), [])
