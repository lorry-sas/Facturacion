"""Example clients to try the billing module locally. Run ``seed_demo`` first (users and tokens).

* Gives the Finance group the billing permissions (start billing, approve preliquidations).
* Creates two active example clients with their fleet:
  - "Transportes del Caribe (ejemplo)": km by GPS (simulated in development).
  - "Logística Andina (ejemplo)": km reported by the client, with the month before last already approved, so the
    manual template pre-fills the starting odometers.
* Writes a km file for last month with anomalies (odometer that goes back, typo, vehicle without movement, a
  missing vehicle, a plate outside the fleet) to try the manual load.

Development only. Idempotent: clients that already exist are left as they are.

Usage: python manage.py seed_billing_demo [--km-file <path>]
"""
import datetime as dt
import random
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import Group, Permission, User
from django.core.management.base import BaseCommand, CommandError

from billing import engine as E
from billing import services, tabular
from billing.models import Client, TariffLine
from quoting.clock import local_today
from quoting.validators import format_nit, nit_check_digit

PERMS = ("activate_billing", "approve_preliquidation")
RATES_O_22 = {2000: 62.4, 3000: 44.1, 4000: 35, 5000: 29.5, 6000: 25.9, 7000: 23.3, 8000: 21.3, 9000: 19.8, 10000: 18.6}
RATES_R_22 = {2000: 35.2, 3000: 24.6, 4000: 19.3, 5000: 16.1, 6000: 14, 7000: 12.5, 8000: 11.4, 9000: 10.5, 10000: 9.8}
RATES_O_17 = {2000: 38.5, 3000: 27.1, 4000: 21.4, 5000: 18, 6000: 15.7, 7000: 14.1, 8000: 12.9}
RATES_R_17 = {2000: 24.8, 3000: 17.2, 4000: 13.6, 5000: 11.4, 6000: 10, 7000: 9, 8000: 8.2}


def nit(base: str) -> str:
    return format_nit(base, nit_check_digit(base))


def plates(n: int, seed: int) -> list[str]:
    rnd, out = random.Random(seed), []
    while len(out) < n:
        p = rnd.choice(["SXT", "TRK", "WMN", "SNL", "TTQ", "GRV"]) + str(rnd.randint(100, 999))
        if p not in out:
            out.append(p)
    return out


class Command(BaseCommand):
    help = "Creates example clients, fleets and an approved month to try billing (development only)."

    def add_arguments(self, parser):
        parser.add_argument("--km-file", default="km_ejemplo_logistica_andina.csv",
                            help="Where to write the example km file for the manual load.")
        parser.add_argument("--force", action="store_true", help="Run even with DEBUG=False.")

    def handle(self, *args, km_file, force, **options):
        if not settings.DEBUG and not force:
            raise CommandError("seed_billing_demo is for local development (use --force).")
        try:
            sales, finance = User.objects.get(username="comercial"), User.objects.get(username="finanzas")
        except User.DoesNotExist:
            raise CommandError("Primero ejecuta: python manage.py seed_demo")
        group, _ = Group.objects.get_or_create(name="Finanzas")
        group.permissions.add(*Permission.objects.filter(content_type__app_label="billing", codename__in=PERMS))
        finance.groups.add(group)
        finance = User.objects.get(pk=finance.pk)  # reload the permission cache

        today = local_today()
        last = E.shift_period(f"{today.year:04d}-{today.month:02d}", -1)
        before = E.shift_period(last, -1)
        start = dt.date.fromisoformat(E.shift_period(before, -1) + "-01")

        caribe = self.client(sales, finance, "Transportes del Caribe (ejemplo)", nit("900111222"), "Barranquilla", "gps", "end",
                             start, [("295/80R22.5", "original", 716, 5500, RATES_O_22), ("295/80R22.5", "retread", 2864, 5500, RATES_R_22)],
                             [(p, "Tractocamión", 4, 16) for p in plates(179, 1)], kmTo=10000)
        andina = self.client(sales, finance, "Logística Andina (ejemplo)", nit("901222333"), "Medellín", "manual", "25",
                             start, [("215/75R17.5", "original", 120, 6000, RATES_O_17), ("215/75R17.5", "retread", 240, 6000, RATES_R_17)],
                             [(p, "Camión sencillo", 2, 4) for p in plates(60, 2)], kmTo=8000, scheme="preferential")

        rnd = random.Random(3)
        andina_plates = list(andina.vehicles.values_list("plate", flat=True))
        p_before = services.open_preliquidation(andina, before, sales)
        closing = {}
        if p_before.status != "approved":
            readings = []
            for p in andina_plates:
                start_km = rnd.randint(80000, 260000)
                km = round(6000 * rnd.uniform(0.85, 1.15))
                readings.append({"plate": p, "km": km, "odometerStart": start_km, "odometerEnd": start_km + km})
            services.load_readings(p_before, readings, sales, "desde archivo de ejemplo")
            services.submit(p_before, sales)
            services.approve(p_before, finance)
        closing = {r.plate: r.odometer_end for r in p_before.readings.all()}

        rows = [["placa", "odometro_inicial", "odometro_final", "km_recorridos", "observacion"]]
        for i, p in enumerate(andina_plates):
            ini, km, note = closing[p], round(6000 * rnd.uniform(0.85, 1.15)), ""
            if i == 3:
                continue  # missing vehicle
            if i == 7:
                end, note = ini - 1200, "Lectura dudosa"
            elif i == 11:
                ini, end = ini + 850, ini + 850 + km
            elif i == 15:
                end = ini
            elif i == 20:
                end, note = ini + 31000, "Posible error de digitación"
            elif i == 26:
                end = ini + 11200
            else:
                end = ini + km
            rows.append([p, ini, end, "", note])
        rows.append(["QWE456", 120000, 126100, "", "Vehículo nuevo sin registrar"])
        Path(km_file).write_bytes(tabular.to_csv(rows))

        self.stdout.write(self.style.SUCCESS("\nListo. Abre http://localhost:3000/clients y http://localhost:3000/billing"))
        self.stdout.write(f"  {caribe.name}: km por GPS (simulado). Prueba {E.shift_period(last, 0)} con «Traer Km Del GPS».")
        self.stdout.write(f"  {andina.name}: km manuales; {before} ya está aprobado.")
        self.stdout.write(f"  Archivo de km de {last} para Andina, con anomalías: {Path(km_file).resolve()}")
        self.stdout.write("  Envía a aprobación con «comercial» y aprueba con «finanzas» (deben ser personas distintas).")

    def client(self, sales, finance, name, tax_id, city, source, cutoff, start, lines, vehicles, kmTo, scheme="standard"):
        found = Client.objects.filter(tax_id=tax_id).first()
        if found:
            self.stdout.write(f"{name} ya existe; no se modifica.")
            return found
        blank = {"name": "", "title": "", "phone": "", "email": ""}
        c = Client.objects.create(
            name=name, tax_id=tax_id, city=city, km_source=source, cutoff=cutoff, start_date=start, scheme=scheme,
            finance_approved_scheme=scheme == "preferential", km_from=2000, km_to=kmTo, km_step=1000,
            invoice_email="facturas@ejemplo.co", withholding_pct=4, ica_per_mille=7 if cutoff == "25" else 9.66,
            vat_withholding_pct=15 if scheme == "preferential" else 0,
            contacts={"operations": {**blank, "name": "Jefe de flota"}, "collections": dict(blank),
                      "billing": {**blank, "name": "Cuentas por pagar", "email": "cxp@ejemplo.co"}},
            created_by=sales, updated_by=sales)
        ids = []
        for i, (size, kind, tires, km, rates) in enumerate(lines):
            ids.append(TariffLine.objects.create(client=c, position=i, size=size, kind=kind, tires=tires, km_per_month=km,
                                                 rates={str(k): str(v) for k, v in rates.items()}).pk)
        services.set_vehicles(c, [{"plate": p, "vehicle_type": t, "tires": {str(ids[0]): a, str(ids[1]): b}} for p, t, a, b in vehicles],
                              sales, origin="datos de ejemplo")
        c.refresh_from_db()
        services.activate(c, finance)
        return c
