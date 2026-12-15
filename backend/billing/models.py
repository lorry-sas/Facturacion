from django.conf import settings
from django.db import models
from django.utils import timezone


def default_contacts():
    blank = {"name": "", "title": "", "phone": "", "email": ""}
    return {"operations": dict(blank), "billing": dict(blank), "collections": dict(blank)}


class Client(models.Model):
    """A client with a signed tires-as-a-service contract: commercial conditions that allow billing to start.

    Usually created from an accepted quote (tariff table and contract terms are copied from the offer the
    client accepted); clients that predate the quoter can be created by hand."""

    STATUSES = [("draft", "Borrador"), ("review", "En revisión"), ("active", "Facturando"),
                ("suspended", "Suspendido"), ("terminated", "Terminado")]
    SCHEMES = [("standard", "Estándar"), ("preferential", "Preferencial")]
    KM_SOURCES = [("gps", "GPS integrado"), ("manual", "Reporte del cliente"), ("inspection", "Inspección de Lorry")]
    CUTOFFS = [("end", "Fin de mes"), ("25", "Día 25"), ("20", "Día 20"), ("15", "Día 15")]

    # General
    name = models.CharField("Razón social", max_length=200)
    tax_id = models.CharField("NIT", max_length=20, unique=True)
    city = models.CharField(max_length=80, blank=True)
    address = models.CharField(max_length=200, blank=True)
    sector = models.CharField(max_length=40, blank=True)
    sales_rep = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name="+")
    quote = models.OneToOneField("quoting.Quote", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="billing_client")
    contract_signed_on = models.DateField(null=True, blank=True)
    contacts = models.JSONField(default=default_contacts)
    status = models.CharField(max_length=12, choices=STATUSES, default="draft")

    # Commercial conditions
    scheme = models.CharField(max_length=12, choices=SCHEMES, default="standard")
    software_pct = models.DecimalField(max_digits=5, decimal_places=2, default=20)
    finance_approved_scheme = models.BooleanField("Finanzas aprobó el esquema preferencial", default=False)
    vat_rate = models.DecimalField(max_digits=5, decimal_places=2, default=19)
    km_source = models.CharField(max_length=12, choices=KM_SOURCES, default="gps")
    start_date = models.DateField("Inicio del servicio (inspección inicial)", null=True, blank=True)
    term_months = models.PositiveSmallIntegerField(default=36)
    renewal_months = models.PositiveSmallIntegerField(default=12)
    notice_days = models.PositiveSmallIntegerField(default=30)
    ipc_month = models.PositiveSmallIntegerField("Mes de ajuste por IPC", default=1)
    cutoff = models.CharField(max_length=4, choices=CUTOFFS, default="end")
    invoice_days = models.PositiveSmallIntegerField("Días para emitir la factura después del corte", default=10)
    payment_days = models.PositiveSmallIntegerField(default=30)
    suspension_days = models.PositiveSmallIntegerField("Días de mora para suspender", default=40)
    reinstall_fee = models.DecimalField(max_digits=14, decimal_places=0, default=0)
    gps_penalty = models.DecimalField(max_digits=14, decimal_places=0, default=0)
    penalty_pct = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    take_or_pay_km = models.PositiveIntegerField(default=0)
    km_from = models.PositiveIntegerField(default=2000)
    km_to = models.PositiveIntegerField(default=10000)
    km_step = models.PositiveIntegerField(default=1000)

    # Km validation limits
    max_km_per_day = models.PositiveIntegerField(default=900)
    deviation_pct = models.PositiveSmallIntegerField(default=40)
    no_signal_days = models.PositiveSmallIntegerField(default=3)

    # Electronic invoice
    invoice_email = models.EmailField(blank=True)
    po_required = models.BooleanField(default=False)
    po_number = models.CharField(max_length=60, blank=True)
    cost_center = models.CharField(max_length=60, blank=True)
    withholding_pct = models.DecimalField("Retención en la fuente (%)", max_digits=5, decimal_places=2, default=4)
    ica_per_mille = models.DecimalField("ReteICA (por mil)", max_digits=6, decimal_places=3, default=0)
    vat_withholding_pct = models.DecimalField("ReteIVA (% del IVA)", max_digits=5, decimal_places=2, default=0)
    invoice_notes = models.TextField(blank=True)

    billing_started_on = models.DateField(null=True, blank=True)
    # Lorry Control Center: code of the client there (empty: it is found by NIT) and last fleet update from it.
    lcc_client_id = models.CharField(max_length=40, blank=True)
    fleet_synced_at = models.DateTimeField(null=True, blank=True)
    activated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="+")
    activated_at = models.DateTimeField(null=True, blank=True)

    version = models.PositiveIntegerField(default=1)  # optimistic locking: every save increments it
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["name"]
        verbose_name = "cliente"
        verbose_name_plural = "clientes"
        permissions = [
            ("activate_billing", "Puede iniciar, suspender o terminar la facturación de un cliente"),
            ("approve_preliquidation", "Puede aprobar preliquidaciones"),
        ]

    def __str__(self):
        return f"{self.name} ({self.tax_id})"

    def terms(self) -> dict:
        """Values the billing engine needs."""
        return {
            "scheme": self.scheme, "softwarePct": self.software_pct, "vatRate": self.vat_rate,
            "kmFrom": self.km_from, "kmTo": self.km_to, "kmStep": self.km_step,
            "maxKmPerDay": self.max_km_per_day, "deviationPct": self.deviation_pct, "noSignalDays": self.no_signal_days,
            "withholdingPct": self.withholding_pct, "icaPerMille": self.ica_per_mille,
            "vatWithholdingPct": self.vat_withholding_pct, "takeOrPayKm": self.take_or_pay_km,
        }


class TariffLine(models.Model):
    """A column of the tariff table: rate per tire-km for each km step of the fleet average.

    In the offer the columns can be one per size and kind (original/retread), one per size, or one for the
    whole fleet; vehicles say how many of their tires fall in each column."""

    KINDS = [("original", "Original"), ("retread", "Reencauche"), ("", "Todas")]

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="lines")
    position = models.PositiveSmallIntegerField(default=0)
    size = models.CharField("Medida", max_length=40, blank=True)
    kind = models.CharField(max_length=10, choices=KINDS, blank=True)
    tires = models.PositiveIntegerField("Llantas contratadas", default=0)
    km_per_month = models.PositiveIntegerField("Km promedio al mes contratados", default=0)
    rates = models.JSONField(default=dict)  # {"2000": "38.50", ...} before VAT

    class Meta:
        ordering = ["position", "id"]

    @property
    def label(self) -> str:
        kind = dict(self.KINDS).get(self.kind, "") if self.kind else ""
        return " · ".join(x for x in (self.size or "Flota", kind) if x)

    def engine_values(self) -> dict:
        return {"id": self.pk, "label": self.label, "size": self.size, "kind": self.kind, "tires": self.tires,
                "kmPerMonth": self.km_per_month, "rates": self.rates}


class Vehicle(models.Model):
    """Fleet in the service (contract annex): how many tires of each tariff line each vehicle carries."""

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="vehicles")
    plate = models.CharField(max_length=10)
    vehicle_type = models.CharField(max_length=40, blank=True)
    tires = models.JSONField(default=dict)  # {"<tariff line id>": count}

    class Meta:
        ordering = ["plate"]
        constraints = [models.UniqueConstraint(fields=["client", "plate"], name="billing_vehicle_unique_plate")]

    def engine_values(self) -> dict:
        return {"plate": self.plate, "type": self.vehicle_type, "tires": {str(k): int(v) for k, v in self.tires.items()}}


class Preliquidation(models.Model):
    """The month's km and amounts of a client, reviewed and approved before the electronic invoice."""

    STATUSES = [("draft", "Borrador"), ("review", "En aprobación"), ("approved", "Aprobada"), ("returned", "Devuelta")]
    SOURCES = [("gps", "GPS integrado"), ("manual", "Cargue manual")]

    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="preliquidations")
    period = models.CharField(max_length=7)  # YYYY-MM, billing month (the cutoff falls in it)
    source = models.CharField(max_length=8, choices=SOURCES)
    status = models.CharField(max_length=10, choices=STATUSES, default="draft")
    date_from = models.DateField()
    date_to = models.DateField()
    load = models.JSONField(default=dict, blank=True)  # origin, file name, rows, errors of the last km load
    summary = models.JSONField(null=True, blank=True)  # amounts frozen at approval
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="+")
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-period", "client__name"]
        constraints = [models.UniqueConstraint(fields=["client", "period"], name="billing_preliquidation_unique_period")]
        verbose_name = "preliquidación"
        verbose_name_plural = "preliquidaciones"

    def __str__(self):
        return f"{self.client.name} · {self.period}"

    @property
    def editable(self) -> bool:
        return self.status in ("draft", "returned")


class KmReading(models.Model):
    """Km of one plate in a month, as loaded (GPS or file), plus the reviewer's decision."""

    ACTIONS = [("measured", "Usar km medido"), ("validated", "Validado con soporte"), ("adjusted", "Ajustar km"),
               ("excluded", "Excluir del periodo")]

    preliquidation = models.ForeignKey(Preliquidation, on_delete=models.CASCADE, related_name="readings")
    plate = models.CharField(max_length=10)
    km = models.IntegerField(null=True, blank=True)
    odometer_start = models.IntegerField(null=True, blank=True)
    odometer_end = models.IntegerField(null=True, blank=True)
    days = models.PositiveSmallIntegerField(null=True, blank=True)
    no_signal_days = models.PositiveSmallIntegerField(null=True, blank=True)
    max_day_km = models.PositiveIntegerField(null=True, blank=True)
    note = models.CharField(max_length=160, blank=True)
    action = models.CharField(max_length=10, choices=ACTIONS, default="measured")
    reason = models.CharField(max_length=300, blank=True)
    adjusted_km = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["plate"]
        constraints = [models.UniqueConstraint(fields=["preliquidation", "plate"], name="billing_reading_unique_plate")]

    def engine_values(self) -> dict:
        return {"plate": self.plate, "km": self.km, "odometerStart": self.odometer_start, "odometerEnd": self.odometer_end,
                "days": self.days, "noSignalDays": self.no_signal_days, "maxDayKm": self.max_day_km, "note": self.note,
                "action": self.action, "reason": self.reason, "adjustedKm": self.adjusted_km}


class BillingEvent(models.Model):
    """Append-only history of a client and its preliquidations."""

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="events")
    preliquidation = models.ForeignKey(Preliquidation, null=True, blank=True, on_delete=models.CASCADE,
                                       related_name="events")
    action = models.CharField(max_length=40)
    message = models.CharField(max_length=300)
    details = models.JSONField(default=dict, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
