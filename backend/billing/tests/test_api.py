"""Clients and billing API: conditions, fleet, activation, km load, review and approval of a preliquidation."""
from django.contrib.auth.models import Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from billing.models import Client, Preliquidation
from quoting.models import IntegrationEvent
from quoting.tests.test_api import API as QUOTING_API
from quoting.tests.test_api import Base as QuotingBase

API = "/api/billing"
GPS = {"GPS_PROVIDER": "billing.integrations.gps.SimulatedProvider"}
RATES_O = {"2000": 40, "3000": 30, "4000": 25, "5000": 20, "6000": 18, "7000": 16, "8000": 15}
RATES_R = {"2000": 20, "3000": 15, "4000": 12, "5000": 10, "6000": 9, "7000": 8, "8000": 7}


def conditions(**changes):
    data = {
        "name": "Transportes de Prueba S.A.S.", "taxId": "900.123.456-8", "city": "Barranquilla",
        "contacts": {"billing": {"name": "Cuentas por pagar", "email": "cxp@cliente.co"},
                     "operations": {"name": "Jefe de flota"}},
        "invoiceEmail": "facturas@cliente.co", "startDate": "2026-09-01", "cutoff": "end",
        "kmFrom": 2000, "kmTo": 8000, "kmStep": 1000, "kmSource": "manual",
        "lines": [{"size": "295/80R22.5", "kind": "original", "tires": 20, "kmPerMonth": 5000, "rates": RATES_O},
                  {"size": "295/80R22.5", "kind": "retread", "tires": 80, "kmPerMonth": 5000, "rates": RATES_R}],
    }
    data.update(changes)
    return data


def user(name, *perms):
    u = User.objects.create_user(name, password="x", first_name=name.title())
    for p in perms:
        u.user_permissions.add(Permission.objects.get(codename=p))
    c = APIClient()
    c.force_authenticate(u)
    return u, c


class Base(TestCase):
    def setUp(self):
        self.ops_user, self.ops = user("operaciones")
        self.fin_user, self.fin = user("finanzas", "activate_billing", "approve_preliquidation")
        self.fin2_user, self.fin2 = user("tesoreria", "approve_preliquidation")

    def create_client(self, **changes):
        r = self.ops.post(f"{API}/clients/", conditions(**changes), format="json")
        self.assertEqual(r.status_code, 201, r.content)
        return r.json()

    def fleet(self, client, n=10):
        o, rt = [x["id"] for x in client["lines"]]
        vehicles = [{"plate": f"TRK{100 + i}", "type": "Tractocamión", "tires": {str(o): 2, str(rt): 8}} for i in range(n)]
        r = self.ops.put(f"{API}/clients/{client['id']}/vehicles/", {"vehicles": vehicles}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def active_client(self, **changes):
        c = self.create_client(**changes)
        self.fleet(c)
        r = self.fin.post(f"{API}/clients/{c['id']}/activate/", {}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def open(self, client, period="2026-11"):
        r = self.ops.post(f"{API}/preliquidations/", {"client": client["id"], "period": period}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        return self.ops.get(f"{API}/preliquidations/{r.json()['id']}/").json()

    def upload(self, p, text, name="km.csv"):
        f = SimpleUploadedFile(name, text.encode("utf-8"), content_type="text/csv")
        return self.ops.post(f"{API}/preliquidations/{p['id']}/upload/", {"file": f, "version": p["version"]})


class Clients(Base):
    def test_invalid_nit_and_duplicates(self):
        r = self.ops.post(f"{API}/clients/", conditions(taxId="900.123.456-0"), format="json")
        self.assertEqual(r.status_code, 409)
        self.assertIn("NIT no es válido", r.json()["detail"])
        self.create_client(taxId="9001234568")
        self.assertEqual(Client.objects.get().tax_id, "900.123.456-8")
        r = self.ops.post(f"{API}/clients/", conditions(), format="json")
        self.assertEqual(r.status_code, 409)

    def test_readiness_and_estimate(self):
        c = self.create_client()
        self.assertFalse(c["readiness"]["ready"])
        self.assertEqual([x["label"] for x in c["readiness"]["checks"] if not x["ok"]], ["Flota por vehículo"])
        # 20 originals and 80 retreads at 5 000 km: fleet average 5 000 -> row 5000
        self.assertEqual((c["estimate"]["tableRow"], c["estimate"]["subtotal"]), (5000, 20 * 20 * 5000 + 10 * 80 * 5000))
        self.assertEqual(c["firstPeriod"]["period"], "2026-09")

    def test_only_billing_managers_activate_and_only_when_ready(self):
        c = self.create_client()
        self.assertEqual(self.ops.post(f"{API}/clients/{c['id']}/activate/", {}, format="json").status_code, 403)
        r = self.fin.post(f"{API}/clients/{c['id']}/activate/", {}, format="json")
        self.assertEqual(r.status_code, 409)
        self.assertIn("Flota por vehículo", r.json()["detail"])
        self.fleet(c)
        r = self.fin.post(f"{API}/clients/{c['id']}/activate/", {}, format="json")
        self.assertEqual((r.status_code, r.json()["status"], r.json()["billingStartedOn"]), (200, "active", "2026-09-01"))

    def test_active_client_keeps_start_date_and_cutoff(self):
        c = self.active_client()
        r = self.ops.put(f"{API}/clients/{c['id']}/", conditions(cutoff="25", version=c["version"]), format="json")
        self.assertEqual(r.status_code, 409)

    def test_stale_version_is_rejected(self):
        c = self.create_client()
        self.assertEqual(self.ops.put(f"{API}/clients/{c['id']}/", conditions(city="Cali", version=c["version"]), format="json").status_code, 200)
        r = self.ops.put(f"{API}/clients/{c['id']}/", conditions(city="Bogotá", version=c["version"]), format="json")
        self.assertEqual(r.status_code, 409)
        self.assertIn("Otra persona", r.json()["detail"])

    def test_fleet_template_and_upload(self):
        c = self.create_client()
        self.fleet(c, n=2)
        r = self.ops.get(f"{API}/clients/{c['id']}/vehicles/template/")
        text = r.content.decode("utf-8-sig")
        self.assertEqual(text.splitlines()[0], "placa;tipo_vehiculo;295/80R22.5 · Original;295/80R22.5 · Reencauche")
        f = SimpleUploadedFile("flota.csv", (text + "xyz-987;Camión;2;4\r\n").encode("utf-8"))
        r = self.ops.post(f"{API}/clients/{c['id']}/vehicles/upload/", {"file": f})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual([v["plate"] for v in r.json()["vehicles"]], ["TRK100", "TRK101", "XYZ987"])

    def test_removing_a_line_removes_its_tires_from_vehicles(self):
        c = self.create_client()
        version = self.fleet(c, n=1)["version"]  # saving the fleet changes the client's version
        lines = [{"id": c["lines"][0]["id"], "size": "295/80R22.5", "kind": "original", "tires": 20, "kmPerMonth": 5000, "rates": RATES_O}]
        r = self.ops.put(f"{API}/clients/{c['id']}/", conditions(lines=lines, version=version), format="json")
        self.assertEqual(r.status_code, 200, r.content)
        v = self.ops.get(f"{API}/clients/{c['id']}/vehicles/").json()["vehicles"][0]
        self.assertEqual(v["tires"], {str(c["lines"][0]["id"]): 2})


class Preliquidations(Base):
    def test_cannot_open_before_billing_starts(self):
        c = self.create_client()
        r = self.ops.post(f"{API}/preliquidations/", {"client": c["id"], "period": "2026-11"}, format="json")
        self.assertEqual(r.status_code, 409)

    def test_manual_load_review_and_approval(self):
        c = self.active_client()
        p = self.open(c)
        self.assertEqual((p["dates"]["from"], p["dates"]["to"], p["source"]), ("2026-11-01", "2026-11-30", "manual"))
        rows = ["placa;odometro_inicial;odometro_final;km_recorridos;observacion"]
        rows += [f"TRK{100 + i};100000;104000;;" for i in range(8)]   # 4 000 km each
        rows += ["TRK108;100000;99000;;Lectura dudosa", "QWE456;1;5001;;"]  # TRK109 is missing
        r = self.upload(p, "\r\n".join(rows))
        self.assertEqual(r.status_code, 200, r.content)
        p = r.json()
        self.assertEqual(p["count"]["pending"], 2)       # odometer back + no data
        self.assertEqual(p["outside"], [{"plate": "QWE456", "km": 5000}])
        # fleet: 10 vehicles × 10 tires; 8 × 4 000 km -> 320 000 tire-km / 100 tires = 3 200 -> row 3000
        self.assertEqual((p["amounts"]["fleetAvgKm"], p["amounts"]["tableRow"]), (3200, 3000))

        r = self.ops.post(f"{API}/preliquidations/{p['id']}/submit/", {"version": p["version"]}, format="json")
        self.assertEqual(r.status_code, 409)
        self.assertIn("Alertas críticas", r.json()["detail"])

        changes = [{"plate": "TRK108", "action": "adjusted", "adjustedKm": 4000, "reason": "Odómetro cambiado, soporte del cliente"},
                   {"plate": "TRK109", "action": "excluded", "reason": "Vehículo en taller todo el mes"}]
        r = self.ops.post(f"{API}/preliquidations/{p['id']}/readings/", {"changes": changes, "version": p["version"]}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        p = r.json()
        self.assertEqual(p["count"]["pending"], 0)
        # 9 × 4 000 km × 10 tires / 100 tires (TRK109 excluded, its tires still count) = 3 600 -> row 3000
        self.assertEqual(p["amounts"]["tableRow"], 3000)
        expected = 30 * 2 * 9 * 4000 + 15 * 8 * 9 * 4000
        self.assertEqual(p["amounts"]["subtotal"], expected)

        r = self.ops.post(f"{API}/preliquidations/{p['id']}/submit/", {"version": p["version"]}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        p = r.json()
        self.assertFalse(p["editable"])
        r = self.ops.post(f"{API}/preliquidations/{p['id']}/readings/", {"changes": [], "version": p["version"]}, format="json")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.ops.post(f"{API}/preliquidations/{p['id']}/approve/", {"version": p["version"]}, format="json").status_code, 403)

        r = self.fin.post(f"{API}/preliquidations/{p['id']}/approve/", {"version": p["version"]}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        p = r.json()
        self.assertEqual((p["status"], p["frozen"], p["amounts"]["subtotal"], p["approvedBy"]), ("approved", True, expected, "Finanzas"))
        event = IntegrationEvent.objects.get(event_type="billing.preliquidation_approved")
        self.assertEqual(event.payload["amounts"]["subtotal"], expected)
        self.assertEqual((event.payload["issueDate"], event.payload["dueDate"]), ("2026-12-10", "2027-01-09"))

        # The frozen amounts do not change if the client's tariffs change later.
        c = self.ops.get(f"{API}/clients/{c['id']}/").json()
        lines = [{**x, "kmPerMonth": x["kmPerMonth"], "rates": {k: v * 2 for k, v in x["rates"].items()}} for x in c["lines"]]
        self.ops.put(f"{API}/clients/{c['id']}/", conditions(lines=lines, version=c["version"]), format="json")
        self.assertEqual(self.ops.get(f"{API}/preliquidations/{p['id']}/").json()["amounts"]["subtotal"], expected)

    def test_submitter_cannot_approve_and_return_needs_a_comment(self):
        c = self.active_client(kmSource="gps")
        p = self.open(c)
        with override_settings(BILLING=GPS):
            p = self.fin.post(f"{API}/preliquidations/{p['id']}/gps/", {"version": p["version"]}, format="json").json()
        self.assertEqual(p["load"]["simulated"], True)
        changes = [{"plate": r["plate"], "action": "validated", "reason": "Revisado con el cliente"} for r in p["rows"] if r["pending"]]
        p = self.fin.post(f"{API}/preliquidations/{p['id']}/readings/", {"changes": changes, "version": p["version"]}, format="json").json()
        p = self.fin.post(f"{API}/preliquidations/{p['id']}/submit/", {"version": p["version"]}, format="json").json()
        self.assertEqual(p["status"], "review")
        r = self.fin.post(f"{API}/preliquidations/{p['id']}/approve/", {"version": p["version"]}, format="json")
        self.assertEqual(r.status_code, 409)
        self.assertIn("otra persona", r.json()["detail"])
        self.assertEqual(self.fin2.post(f"{API}/preliquidations/{p['id']}/return/", {"version": p["version"]}, format="json").status_code, 409)
        r = self.fin2.post(f"{API}/preliquidations/{p['id']}/return/", {"comment": "Revisa TMP", "version": p["version"]}, format="json")
        self.assertEqual(r.json()["status"], "returned")
        self.assertEqual(r.json()["history"][0]["message"], "Devolvió: Revisa TMP")

    def test_gps_not_configured(self):
        c = self.active_client(kmSource="gps")
        p = self.open(c)
        with override_settings(BILLING={"GPS_PROVIDER": None}):
            r = self.ops.post(f"{API}/preliquidations/{p['id']}/gps/", {}, format="json")
        self.assertEqual(r.status_code, 409)
        self.assertIn("no está configurada", r.json()["detail"])

    def test_km_template_prefills_previous_closing(self):
        c = self.active_client()
        p = self.open(c, "2026-10")
        self.upload(p, "placa;odometro_inicial;odometro_final\r\nTRK100;1000;6000")
        p2 = self.open(c, "2026-11")
        lines = self.ops.get(f"{API}/preliquidations/{p2['id']}/template/").content.decode("utf-8-sig").splitlines()
        self.assertEqual(lines[1], "TRK100;6000;;;")

    def test_overview_of_a_month(self):
        c = self.active_client()
        self.create_client(name="Otro Cliente S.A.S.", taxId="800.197.268-4")
        self.open(c)
        rows = self.ops.get(f"{API}/periods/?period=2026-11").json()["rows"]
        self.assertEqual([(r["client"]["name"], r["canOpen"], bool(r["preliquidation"])) for r in rows],
                         [("Transportes de Prueba S.A.S.", True, True), ("Otro Cliente S.A.S.", False, False)])


@override_settings(QUOTING={"SIMULATOR_URL": "https://portal.test/simulator/", "ACCEPT_RATE": "100/min"})
class FromAcceptedQuote(QuotingBase):
    def test_client_is_created_with_the_accepted_tariff_table(self):
        cache.clear()
        self.create_policy(tariffMargin="10", minIrr="20")
        quote = self.create_quote()
        r = self.sales.post(f"{QUOTING_API}/quotes/{quote['id']}/links/", {}, format="json")
        token = r.json()["url"].rsplit("/", 1)[1]
        offer = self.anon.get(f"{QUOTING_API}/public/simulator/{token}/").json()
        r = self.anon.post(f"{QUOTING_API}/public/simulator/{token}/accept/", {
            "acceptorName": "María López", "acceptorTitle": "Jefe de flota", "acceptorEmail": "flota@cliente.co",
            "acceptorPhone": "+57 310 555 1234", "acceptOffer": True, "acceptDataProcessing": True,
            "offerHash": offer["offerHash"], "vatIncluded": False,
            "simulation": [{"tires": l["tires"], "kmPerMonth": l["kmPerMonth"]} for l in offer["lines"]]}, format="json")
        self.assertEqual(r.status_code, 201, r.content)

        pending = self.sales.get(f"{API}/clients/from-quote/").json()
        self.assertEqual([q["number"] for q in pending], [quote["number"]])
        r = self.sales.post(f"{API}/clients/from-quote/", {"quote": quote["id"]}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        c = r.json()
        self.assertEqual((c["name"], c["taxId"], c["quote"]["number"]), ("Transportes de Prueba S.A.S.", "900.123.456-8", quote["number"]))
        self.assertEqual(c["contacts"]["operations"]["email"], "flota@cliente.co")
        self.assertEqual(len(c["lines"]), len(offer["lines"]))
        first = offer["lines"][0]
        self.assertEqual(c["lines"][0]["rates"][str(first["rows"][0][0])], first["rows"][0][1])
        self.assertEqual(self.sales.get(f"{API}/clients/from-quote/").json(), [])
        self.assertEqual(self.sales.post(f"{API}/clients/from-quote/", {"quote": quote["id"]}, format="json").status_code, 409)
