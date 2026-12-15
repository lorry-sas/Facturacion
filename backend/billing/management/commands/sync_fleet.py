"""Brings every billing client's fleet from Lorry Control Center (to schedule, e.g. daily or before the cutoff).

Usage: python manage.py sync_fleet [--client <id>] [--dry-run]

Only clients with tariff lines and status active, in review or draft are synced. Tires without a tariff line are
left out and reported, so they can be fixed in Lorry Control Center or with a new line in the client.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from billing import fleet, services
from billing.models import Client


class Command(BaseCommand):
    help = "Brings each client's vehicles and tires from Lorry Control Center."

    def add_arguments(self, parser):
        parser.add_argument("--client", type=int, help="Only this client id.")
        parser.add_argument("--dry-run", action="store_true", help="Show the changes without saving them.")
        parser.add_argument("--user", default="", help="Username recorded in the history (default: none).")

    def handle(self, *args, client, dry_run, user, **options):
        if fleet.provider() is None:
            raise CommandError("BILLING['FLEET_PROVIDER'] no está configurado.")
        who = get_user_model().objects.filter(username=user).first() if user else None
        qs = Client.objects.filter(status__in=["draft", "review", "active"]).exclude(lines=None).distinct()
        if client:
            qs = qs.filter(pk=client)
        failed = 0
        for c in qs.order_by("name"):
            try:
                r = services.sync_fleet(c, who, dry_run=dry_run)
            except services.BusinessError as e:
                failed += 1
                self.stderr.write(f"{c.name}: {e}")
                continue
            self.stdout.write(f"{c.name}: {len(r['vehicles'])} vehículos · {len(r['added'])} nuevos · "
                              f"{len(r['removed'])} retirados · {len(r['changed'])} con cambios"
                              + (f" · {sum(u['count'] for u in r['unmatched'])} llantas sin línea de tarifa" if r["unmatched"] else ""))
        self.stdout.write(self.style.SUCCESS("Simulación: no se guardó nada." if dry_run else "Listo."))
        if failed:
            raise CommandError(f"{failed} clientes no se pudieron sincronizar.")
