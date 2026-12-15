# Fleet API of Lorry Control Center (for billing)

Lorry Control Center is the source of truth for each client's vehicles and the tires mounted on them. The billing module reads them from this endpoint (`billing.fleet.LorryControlCenterProvider`) to turn each vehicle's km into tire-km. Lorry Control Center must expose it; this document is the contract.

## Request

```
GET {BASE_URL}/billing/fleet/?taxId=900.123.456-8
GET {BASE_URL}/billing/fleet/?clientId=C-77
Authorization: Token <service token>
Accept: application/json
```

- `taxId`: client NIT with check digit, as billing stores it (`900.123.456-8`). Lorry Control Center should compare NITs ignoring dots, spaces and the dash.
- `clientId`: code of the client in Lorry Control Center. Billing sends it instead of `taxId` when the client has one (field "Código en Lorry Control Center", General tab).
- Authentication: a token of a service user with read-only access to fleets. The scheme is configurable (`Token` by default, `Bearer` for JWT).

## Response `200`

```json
{
  "client": {"id": "C-77", "name": "Transportes del Caribe S.A.S.", "taxId": "900111222-5"},
  "vehicles": [
    {
      "plate": "SXT101",
      "type": "Tractocamión",
      "inService": true,
      "tires": [
        {"position": "1LI", "size": "295/80R22.5", "kind": "original"},
        {"position": "1LD", "size": "295/80R22.5", "kind": "original"},
        {"position": "2LIE", "size": "295/80R22.5", "kind": "retread"}
      ]
    },
    {
      "plate": "R78557",
      "type": "Semirremolque",
      "inService": true,
      "tires": [{"size": "295/80R22.5", "kind": "retread", "count": 12}]
    }
  ],
  "next": null
}
```

| Field | Type | Description |
|---|---|---|
| `vehicles[].plate` | string | Plate. Billing keeps only letters and digits, uppercase. Tractor and trailer are two vehicles, each with its own tires. |
| `vehicles[].type` | string | Vehicle type, shown in billing. |
| `vehicles[].inService` | boolean | Optional, default `true`. Vehicles with `false` (left the program) are ignored. Better: do not send them. |
| `vehicles[].tires[]` | array | Tires mounted now. Either one item per tire (with `position`) or one item per size and kind with `count`. Spare tires must not be sent. |
| `tires[].size` | string | Size, e.g. `295/80R22.5`. Spaces and `R`/`r` variants are tolerated. |
| `tires[].kind` | string | `original` or `retread` (also `nueva` / `reencauche`). Empty if unknown. |
| `tires[].count` | integer | Optional, default 1. |
| `next` | string or null | URL of the next page (absolute on the same server, or relative). Billing follows it until `null`. |

## Errors

| Status | Meaning in billing |
|---|---|
| `404` | The client does not exist in Lorry Control Center: the user is asked to check the NIT or the client code. |
| `401` / `403` | Wrong service token. |
| Others, timeout | Shown as "intenta de nuevo más tarde"; nothing changes in billing. |

## How billing uses it

1. Each tire is assigned to one of the client's tariff lines: same size and kind; else a line for every kind of that size; else a line for every size of that kind; else a single line for the whole fleet. Tires that fit no line are reported and not billed (e.g. super single tires outside the program).
2. In the client page, "Traer De Lorry Control Center" shows the resulting fleet and what changes (new vehicles, vehicles that leave, changed tires). The user saves it, and the history records the update.
3. `python manage.py sync_fleet` does the same for every client without asking (to schedule daily or before each cutoff); `--dry-run` only shows the changes.

## Settings in billing

```python
BILLING = {
    "FLEET_PROVIDER": "billing.fleet.LorryControlCenterProvider",
    "LORRY_CONTROL_CENTER": {
        "BASE_URL": "https://app.lorry.la/api",
        "TOKEN": os.environ["LCC_API_TOKEN"],
        "AUTH_SCHEME": "Token",
        "TIMEOUT": 20,
    },
}
```

If billing runs inside the Lorry Control Center Django project, the provider can instead read the fleet models directly: subclass `billing.fleet.FleetProvider` and return the same structure from `fetch(client)`.
