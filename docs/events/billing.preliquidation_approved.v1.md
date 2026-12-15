# Event `billing.preliquidation_approved` (version 1)

Emitted when Finance approves a client's monthly preliquidation. The amounts are frozen at that moment: the electronic invoicing system issues the invoice from this payload, without recalculating anything.

## Delivery

Same transactional outbox as the onboarding events: rows of `quoting_integrationevent` with `event_type = 'billing.preliquidation_approved'`, saved in the same transaction as the approval and delivered at least once (deduplicate with `eventId`). If the preliquidation is reopened and approved again, a new event is emitted; the consumer must replace the previous one for the same `preliquidation.id` if the invoice was not issued yet.

## Payload

| Field | Type | Description |
|---|---|---|
| `eventId` | string (UUID) | Unique id of the event. |
| `occurredAt` | string (ISO 8601) | When the approval was registered. |
| `preliquidation.id` / `.period` | integer / string | Preliquidation and billed period (`YYYY-MM`). |
| `preliquidation.from` / `.to` | string (date) | Days covered by the period (from the start of service in the first one). |
| `preliquidation.source` | string | `gps` or `manual`: where the km came from. |
| `client.id` / `.name` / `.taxId` | integer / string | Client and NIT with check digit. |
| `client.invoiceEmail` | string | E-mail registered with the DIAN to receive the invoice. |
| `client.purchaseOrder` / `.costCenter` / `.notes` | string | To print on the invoice (empty if not required). |
| `issueDate` / `dueDate` | string (date) | Issue date (cutoff + days) and due date (issue + payment days). |
| `fleetAvgKm` / `tableRow` | string / integer | Fleet average km per tire (Σ km × tires ÷ all tires) and the tariff-table row it selects. |
| `lines[]` | array | One per tariff line: `label`, `size`, `kind`, `tires`, `tireKm`, `rate` (per tire-km, before VAT), `subtotal`. |
| `amounts` | object | Integers in pesos: `subtotal`, `cpk`, `software` (part without VAT in the preferential scheme), `vat`, `total`, `withholding`, `ica`, `vatWithholding`, `net`. |
| `vatRate` | string | VAT rate (%) applied to the `cpk` part. |

## Example

```json
{
  "eventId": "0d7c1d1e-5f7f-4b7e-9a63-6f0b1b2b7c40",
  "occurredAt": "2026-12-15T15:31:02.118204+00:00",
  "preliquidation": {"id": 2, "period": "2026-11", "from": "2026-11-01", "to": "2026-11-30", "source": "gps"},
  "client": {"id": 1, "name": "Transportes del Caribe", "taxId": "900.111.222-5", "invoiceEmail": "facturas@caribe.co",
             "purchaseOrder": "", "costCenter": "", "notes": ""},
  "issueDate": "2026-12-10", "dueDate": "2027-01-09",
  "fleetAvgKm": "5087.61", "tableRow": 5000,
  "lines": [{"label": "295/80R22.5 · Original", "size": "295/80R22.5", "kind": "original", "tires": 716,
             "tireKm": 3642010, "rate": "29.50", "subtotal": 107439295}],
  "amounts": {"subtotal": 342046276, "cpk": 342046276, "software": 0, "vat": 64988792, "total": 407035068,
              "withholding": 13681851, "ica": 3304167, "vatWithholding": 0, "net": 390049050},
  "vatRate": "19.00"
}
```
