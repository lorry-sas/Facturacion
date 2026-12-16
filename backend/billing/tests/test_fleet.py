"""Fleet from Lorry Control Center: tire-to-line matching, the HTTP client, the preview endpoint and the sync command."""
import io
import json
import urllib.error
from types import SimpleNamespace
from unittest import mock

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

from billing.integrations import lcc as fleet
from billing.models import Client

from .test_api import API, Base

ORIGINAL = SimpleNamespace(pk=1, size="295/80R22.5", kind="original")
RETREAD = SimpleNamespace(pk=2, size="295/80R22.5", kind="retread")
STEER = SimpleNamespace(pk=3, size="315/80R22.5", kind="")
WHOLE = SimpleNamespace(pk=9, size="", kind="")


class Matching(SimpleTestCase):
    def test_size_spelling_and_kind_words_are_normalized(self):
        self.assertIs(fleet.match_line([ORIGINAL, RETREAD], "295/80 R22,5", "Reencauche"), RETREAD)
        self.assertIs(fleet.match_line([ORIGINAL, RETREAD], "295/80r22.5", "nueva"), ORIGINAL)

    def test_most_specific_line_wins(self):
        self.assertIs(fleet.match_line([WHOLE, STEER], "315/80R22.5", "retread"), STEER)
        self.assertIs(fleet.match_line([WHOLE, STEER], "11R22.5", "original"), WHOLE)

    def test_a_tire_without_line_is_reported(self):
        r = fleet.map_fleet([ORIGINAL, RETREAD], [
            {"plate": "trk-101", "type": "Tractocamión", "tires": [
                {"size": "295/80R22.5", "kind": "original", "position": "1LI"},
                {"size": "295/80R22.5", "kind": "original", "position": "1LD"},
                {"size": "295/80R22.5", "kind": "retread", "count": 8},
                {"size": "385/65R22.5", "kind": "original", "count": 2}]},
            {"plate": "TRK101", "tires": []}])
        self.assertEqual(r["vehicles"][0]["plate"], "TRK101")
        self.assertEqual(r["unmatched"], [{"plate": "TRK101", "size": "385/65R22.5", "kind": "original", "count": 2}])
        self.assertEqual(r["duplicates"], ["TRK101"])

    def test_one_item_per_tire_or_per_size_with_count(self):
        r = fleet.map_fleet([ORIGINAL, RETREAD], [{"plate": "ABC123", "tires": [
            {"size": "295/80R22.5", "kind": "original", "position": "1LI"},
            {"size": "295/80R22.5", "kind": "original", "position": "1LD"},
            {"size": "295/80R22.5", "kind": "retread", "count": 8}]}])
        self.assertEqual(r["vehicles"][0]["tires"], {"1": 2, "2": 8})


def response(body, status=200):
    class R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    return R(json.dumps(body).encode())


class HttpProvider(SimpleTestCase):
    customer = SimpleNamespace(lcc_client_id="", tax_id="900.123.456-8")

    def provider(self):
        return fleet.LorryControlCenterProvider(base_url="https://lcc.test/api/", token="abc")

    def test_follows_pages_and_sends_the_token(self):
        pages = [response({"vehicles": [{"plate": "A1", "tires": []}], "next": "/api/billing/fleet/?taxId=x&page=2"}),
                 response({"vehicles": [{"plate": "B2", "tires": []}, {"plate": "C3", "inService": False}], "next": None})]
        with mock.patch("urllib.request.urlopen", side_effect=pages) as m:
            out = self.provider().fetch(self.customer)
        self.assertEqual([v["plate"] for v in out], ["A1", "B2"])  # out of service is left out
        first = m.call_args_list[0].args[0]
        self.assertEqual(first.full_url, "https://lcc.test/api/billing/fleet/?taxId=900.123.456-8")
        self.assertEqual(first.get_header("Authorization"), "Token abc")
        self.assertEqual(m.call_args_list[1].args[0].full_url, "https://lcc.test/api/billing/fleet/?taxId=x&page=2")

    def test_uses_the_client_code_when_there_is_one(self):
        with mock.patch("urllib.request.urlopen", return_value=response({"vehicles": []})) as m:
            self.provider().fetch(SimpleNamespace(lcc_client_id="C-77", tax_id="900"))
        self.assertTrue(m.call_args.args[0].full_url.endswith("/billing/fleet/?clientId=C-77"))

    def test_errors_become_messages_for_the_user(self):
        cases = [(urllib.error.HTTPError("u", 404, "", {}, None), "no encontró este cliente"),
                 (urllib.error.HTTPError("u", 401, "", {}, None), "credenciales"),
                 (urllib.error.URLError("down"), "No fue posible conectarse")]
        for exc, text in cases:
            with mock.patch("urllib.request.urlopen", side_effect=exc), self.assertRaisesRegex(fleet.FleetError, text):
                self.provider().fetch(self.customer)

    def test_refuses_pagination_to_another_host(self):
        with mock.patch("urllib.request.urlopen", return_value=response({"vehicles": [], "next": "https://evil.test/x"})), \
                self.assertRaisesRegex(fleet.FleetError, "otro servidor"):
            self.provider().fetch(self.customer)


class FakeProvider(fleet.FleetProvider):
    name = "Lorry Control Center"
    vehicles = [
        {"plate": "TRK100", "type": "Tractocamión", "tires": [{"size": "295/80R22.5", "kind": "original", "count": 2},
                                                             {"size": "295/80R22.5", "kind": "retread", "count": 10}]},
        {"plate": "TRK101", "type": "Tractocamión", "tires": [{"size": "295/80R22.5", "kind": "original", "count": 2},
                                                             {"size": "295/80R22.5", "kind": "retread", "count": 8}]},
        {"plate": "NEW999", "type": "Tractocamión", "tires": [{"size": "295/80 R22.5", "kind": "Reencauche", "count": 8},
                                                             {"size": "385/65R22.5", "kind": "original", "count": 2}]},
    ]

    def fetch(self, client):
        return self.vehicles


@override_settings(BILLING={"FLEET_PROVIDER": "billing.tests.test_fleet.FakeProvider"})
class FleetEndpoint(Base):
    def test_preview_shows_changes_and_saving_records_the_sync(self):
        c = self.create_client()
        self.fleet(c, n=3)  # TRK100..TRK102 with 2 + 8
        r = self.ops.get(f"{API}/clients/{c['id']}/vehicles/lcc/")
        self.assertEqual(r.status_code, 200, r.content)
        d = r.json()
        self.assertEqual((d["added"], d["removed"], d["changed"]), (["NEW999"], ["TRK102"], ["TRK100"]))
        self.assertEqual(d["unmatched"], [{"plate": "NEW999", "size": "385/65R22.5", "kind": "original", "count": 2}])
        self.assertEqual(Client.objects.get(pk=c["id"]).vehicles.count(), 3)  # nothing saved yet

        version = self.ops.get(f"{API}/clients/{c['id']}/vehicles/").json()["version"]
        r = self.ops.put(f"{API}/clients/{c['id']}/vehicles/", {"vehicles": d["vehicles"], "version": version, "source": "lcc"},
                         format="json")
        self.assertEqual(r.status_code, 200, r.content)
        detail = self.ops.get(f"{API}/clients/{c['id']}/").json()
        self.assertIsNotNone(detail["fleetSyncedAt"])
        self.assertEqual(detail["vehicleCount"], 3)
        self.assertTrue(detail["fleetProvider"]["available"])
        history = self.ops.get(f"{API}/clients/{c['id']}/history/").json()
        self.assertIn("desde Lorry Control Center", history[0]["message"])

    def test_sync_command_replaces_the_fleet(self):
        c = self.create_client()
        out = io.StringIO()
        call_command("sync_fleet", "--dry-run", stdout=out)
        self.assertEqual(Client.objects.get(pk=c["id"]).vehicles.count(), 0)
        call_command("sync_fleet", stdout=out)
        client = Client.objects.get(pk=c["id"])
        self.assertEqual(sorted(client.vehicles.values_list("plate", flat=True)), ["NEW999", "TRK100", "TRK101"])
        self.assertIsNotNone(client.fleet_synced_at)
        self.assertIn("2 llantas sin línea de tarifa", out.getvalue())

    def test_needs_tariff_lines(self):
        c = self.create_client(lines=[])
        r = self.ops.get(f"{API}/clients/{c['id']}/vehicles/lcc/")
        self.assertEqual(r.status_code, 409)
        self.assertIn("líneas de tarifa", r.json()["detail"])


@override_settings(BILLING={})
class WithoutProvider(Base):
    def test_unavailable_when_not_configured(self):
        c = self.create_client()
        r = self.ops.get(f"{API}/clients/{c['id']}/vehicles/lcc/")
        self.assertEqual(r.status_code, 409)
        self.assertIn("no está configurada", r.json()["detail"])
        self.assertFalse(self.ops.get(f"{API}/clients/{c['id']}/").json()["fleetProvider"]["available"])
