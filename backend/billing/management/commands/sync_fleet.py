"""Brings every billing client's fleet from Lorry Control Center (to schedule, e.g. daily or before the cutoff).

Usage:
    python manage.py sync_fleet [--client <id>] [--user <username>] [--dry-run] [--verbose]

Only clients with tariff lines and status active, in review or draft are synced. Tires without a tariff line are
left out and reported, so they can be fixed in Lorry Control Center or with a new line in the client.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from billing.services import BusinessError, fleet_service


class Command(BaseCommand):
    help = "Brings each client's vehicles and tires from Lorry Control Center."

    def add_arguments(self, parser):
        parser.add_argument("--client", type=int, help="Only this client id.")
        parser.add_argument("--dry-run", action="store_true", help="Show the changes without saving them.")
        parser.add_argument("--user", default="", help="Username recorded in the history (default: none).")
        parser.add_argument("--verbose", action="store_true", help="Show detailed execution info.")

    def handle(self, *args, client, dry_run, user, verbose, **options):
        who = get_user_model().objects.filter(username=user).first() if user else None
        if verbose:
            self.stdout.write(
                f"Sincronizando flota desde LCC (client={client or 'todos'}, user={user or 'sistema'}, dry_run={dry_run})"
            )

        try:
            results = fleet_service.sync_all_fleets(client_id=client, user=who, dry_run=dry_run)
        except BusinessError as e:
            raise CommandError(str(e))

        failed = 0
        for item in results:
            c = item["client"]
            if not item["ok"]:
                failed += 1
                self.stderr.write(self.style.ERROR(f"{c.name}: {item['error']}"))
                continue
            r = item["data"]
            unmatched_total = sum(u["count"] for u in r["unmatched"])
            suffix = f" · {unmatched_total} llantas sin línea de tarifa" if unmatched_total else ""
            self.stdout.write(
                f"{c.name}: {len(r['vehicles'])} vehículos · {len(r['added'])} nuevos · "
                f"{len(r['removed'])} retirados · {len(r['changed'])} con cambios{suffix}"
            )

        ok_count = len(results) - failed
        summary = f"Resumen: {ok_count} sincronizados, {failed} con error."
        self.stdout.write(
            self.style.SUCCESS(f"Simulación: no se guardó nada. {summary}" if dry_run else f"Listo. {summary}")
        )
        if failed:
            raise CommandError(f"{failed} clientes no se pudieron sincronizar.")
