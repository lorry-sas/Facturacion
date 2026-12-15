"""Invoice breakdown for the client: the Excel workbook and the e-mail with it."""
import io
import zipfile

from django.core import mail
from django.test import override_settings

from billing import tabular
from billing.models import Client

from .test_api import API, Base

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def km_file(km_by_plate):
    return "placa;km_recorridos\n" + "".join(f"{p};{k}\n" for p, k in km_by_plate.items())


class Breakdown(Base):
    def approved(self, take_or_pay=0, **changes):
        c = self.active_client(contacts={"billing": {"name": "Cuentas por pagar", "email": "cxp@cliente.co"},
                                         "collections": {"name": "Cartera", "email": "cartera@cliente.co"},
                                         "operations": {"name": "Jefe de flota"}}, takeOrPayKm=take_or_pay, **changes)
        p = self.open(c)
        # 10 vehicles x (2 originals + 8 retreads); nine ran 5 000 km, one did not move: average 4 500 -> row 4000.
        r = self.upload(p, km_file({**{f"TRK{100 + i}": 5000 for i in range(9)}, "TRK109": 0}))
        self.assertEqual(r.status_code, 200, r.content)
        p = r.json()
        p = self.ops.post(f"{API}/preliquidations/{p['id']}/submit/", {"version": p["version"]}, format="json").json()
        r = self.fin.post(f"{API}/preliquidations/{p['id']}/approve/", {"version": p["version"]}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        return c, r.json()

    def workbook(self, p):
        r = self.ops.get(f"{API}/preliquidations/{p['id']}/breakdown/")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r["Content-Type"], XLSX)
        return r.content, tabular.read_table("d.xlsx", r.content)

    def test_workbook_has_every_vehicle_line_with_its_own_km_and_the_invoice_totals(self):
        c, p = self.approved()
        content, rows = self.workbook(p)
        text = [" | ".join(x for x in row if x) for row in rows]
        self.assertTrue(text[0].startswith("Desglose de facturación"))
        self.assertNotIn("BORRADOR", text[0])
        self.assertIn("Periodo facturado del 1 de noviembre de 2026 al 30 de noviembre de 2026", text)
        avg = next(row for row in rows if row and row[1] == "Kilometraje promedio mes")
        self.assertEqual(float(avg[5]), 4500)
        row = next(row for row in rows if row and row[1] == "Fila de la tabla aplicada")
        self.assertEqual(row[5], "4000")
        vehicle_rows = [row for row in rows if len(row) > 2 and row[2].startswith("TRK")]
        self.assertEqual(len(vehicle_rows), 20)  # one row per vehicle and line
        trk100 = [row for row in vehicle_rows if row[2] == "TRK100"]
        # Ítem, placa, tipo, línea, km, neumáticos, total km, CPK, facturar
        self.assertEqual([x[5:10] for x in trk100], [["5000", "2", "10000", "25", "250000"], ["5000", "8", "40000", "12", "480000"]])
        idle = [row for row in vehicle_rows if row[2] == "TRK109"]
        self.assertEqual({x[9] for x in idle}, {"0"})
        total = next(row for row in rows if "TOTAL FACTURACIÓN" in row)
        self.assertEqual(round(float(total[-1])), p["amounts"]["total"])
        self.assertEqual(p["amounts"]["subtotal"], 9 * (2 * 5000 * 25 + 8 * 5000 * 12))
        self.assertEqual((p["amounts"]["vehicles"], p["amounts"]["billedVehicles"]), (10, 9))  # counts, not the detail
        sheet = zipfile.ZipFile(io.BytesIO(content)).read("xl/worksheets/sheet1.xml").decode()
        self.assertIn("<f>F12*G12</f>", sheet)  # the client can follow the math

    def test_frozen_at_approval_even_if_the_fleet_changes(self):
        c, p = self.approved()
        before = self.workbook(p)[1]
        version = Client.objects.get(pk=c["id"]).version
        r = self.ops.put(f"{API}/clients/{c['id']}/vehicles/", {"vehicles": [], "version": version}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.workbook(p)[1], before)

    def test_take_or_pay_adds_the_missing_tire_km(self):
        c, p = self.approved(take_or_pay=5000)
        rows = self.workbook(p)[1]
        adjust = [row for row in rows if len(row) > 2 and row[2] == "Take or pay"]
        # Measured 9 x 5 000 per tire; the minimum is 10 vehicles x 5 000: 2 x 5 000 original and 8 x 5 000 retread missing.
        # At the row of the minimum (5000), as every line of the invoice.
        self.assertEqual([(x[7], x[8]) for x in adjust], [("10000", "20"), ("40000", "10")])
        trk100 = [row for row in rows if len(row) > 2 and row[2] == "TRK100"]
        self.assertEqual([x[8] for x in trk100], ["20", "10"])
        total = next(row for row in rows if "TOTAL FACTURACIÓN" in row)
        self.assertEqual(round(float(total[-1])), p["amounts"]["total"])

    def test_preferential_scheme_splits_cpk_and_software(self):
        c, p = self.approved(scheme="preferential", softwarePct=20, financeApprovedScheme=True)
        rows = self.workbook(p)[1]
        header = next(row for row in rows if row and row[1] == "Ítem")
        self.assertEqual(header[8:13], ["CPK", "Software", "Costo CPK", "Costo software", "Facturar"])
        labels = {row[-2]: row[-1] for row in rows if len(row) > 2 and row[-2] in ("CPK", "Software (sin IVA)", "IVA 19% sobre CPK")}
        self.assertEqual(round(float(labels["Software (sin IVA)"])), p["amounts"]["software"])
        self.assertEqual(round(float(labels["IVA 19% sobre CPK"])), p["amounts"]["vat"])

    def test_draft_before_approval(self):
        c = self.active_client()
        p = self.open(c)
        self.upload(p, km_file({f"TRK{100 + i}": 5000 for i in range(10)}))
        rows = self.workbook(p)[1]
        self.assertIn("BORRADOR", rows[0][1])
        r = self.ops.post(f"{API}/preliquidations/{p['id']}/breakdown/send/", {"to": ["cxp@cliente.co"]}, format="json")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(BILLING={"BREAKDOWN_CC": ["facturacion@lorry.la"], "BREAKDOWN_REPLY_TO": "cartera@lorry.la"})
    def test_send_to_the_client(self):
        c, p = self.approved()
        self.assertEqual(p["breakdown"]["recipients"], ["cxp@cliente.co", "cartera@cliente.co"])
        self.assertIsNone(p["breakdown"]["lastSent"])
        r = self.ops.post(f"{API}/preliquidations/{p['id']}/breakdown/send/",
                          {"to": ["cxp@cliente.co"], "message": "Quedamos atentos."}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(len(mail.outbox), 1)
        m = mail.outbox[0]
        self.assertEqual((m.to, m.cc, m.reply_to), (["cxp@cliente.co"], ["facturacion@lorry.la"], ["cartera@lorry.la"]))
        self.assertIn("Noviembre 2026", m.subject)
        self.assertIn("Hola Cuentas por pagar", m.body)
        self.assertIn("Quedamos atentos.", m.body)
        name, content, mime = m.attachments[0]
        self.assertTrue(name.startswith("Desglose 2026-11") and name.endswith(".xlsx"))
        self.assertEqual(mime, XLSX)
        d = r.json()
        self.assertEqual(d["breakdown"]["lastSent"]["to"], ["cxp@cliente.co"])
        self.assertIn("Envió el desglose", d["history"][0]["message"])

    def test_invalid_recipient(self):
        c, p = self.approved()
        r = self.ops.post(f"{API}/preliquidations/{p['id']}/breakdown/send/", {"to": ["no-es-correo"]}, format="json")
        self.assertEqual(r.status_code, 409)
        self.assertIn("no es válido", r.json()["detail"])
