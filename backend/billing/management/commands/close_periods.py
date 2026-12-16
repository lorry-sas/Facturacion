"""Monthly billing close (schedule it daily, e.g. at 6:00): for each active client whose cutoff has passed, opens
the preliquidation of the month just closed, brings the fleet from Lorry Control Center and the km from the GPS
platform. It never replaces what a person did. See billing/closing.py.

Usage: python manage.py close_periods [--client <id>] [--date YYYY-MM-DD] [--dry-run]
"""
import datetime as dt

from django.core.management.base import BaseCommand, CommandError

from billing import closing

ICONS = {"opened": "Abierta", "updated": "Completada", "skipped": "Sin cambios", "error": "Error"}


class Command(BaseCommand):
    help = "Opens each client's preliquidation once its cutoff passes and brings fleet and km."

    def add_arguments(self, parser):
        parser.add_argument("--client", type=int, help="Only this client id.")
        parser.add_argument("--date", help="Run as if today were this date (YYYY-MM-DD).")
        parser.add_argument("--dry-run", action="store_true", help="Show what would be done without doing it.")

    def handle(self, *args, client, date, dry_run, **options):
        try:
            today = dt.date.fromisoformat(date) if date else None
        except ValueError:
            raise CommandError("--date debe tener la forma AAAA-MM-DD.")
        results = closing.close_periods(today=today, client_id=client, dry_run=dry_run)
        for r in results:
            self.stdout.write(f"{r['client'].name} · {r['period'] or '-'} · {ICONS[r['status']]}")
            for n in r["notes"]:
                self.stdout.write(f"   ✓ {n}")
            for t in r["todo"]:
                self.stdout.write(f"   • {t}")
        if not results:
            self.stdout.write("No hay clientes activos.")
        self.stdout.write(self.style.SUCCESS("Simulación: no se hizo nada." if dry_run else "Listo."))
        errors = sum(r["status"] == "error" for r in results)
        if errors:
            raise CommandError(f"{errors} clientes con error.")
