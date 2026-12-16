# Facturacion

Módulo de facturación automática de Lorry Control Center (Django + Next.js): condiciones comerciales de cada cliente y preliquidación mensual de la factura por km.

## Qué hace

- **Clientes.** Condiciones comerciales que habilitan la facturación: esquema (estándar o preferencial), fuente de los km, vigencia, corte y plazos, tabla de tarifas, flota por vehículo y datos de factura electrónica. El cliente se crea desde la oferta aceptada en el cotizador y trae su tabla de tarifas. Una lista de verificación indica qué falta; Finanzas da «Iniciar Facturación».
- **Flota desde Lorry Control Center.** Los vehículos de cada cliente y las llantas montadas en cada uno se traen de Lorry Control Center: cada llanta se asigna a la línea de tarifa por medida y tipo, se muestran los vehículos nuevos, los que salen y los que cambiaron, y al guardar queda registrada la actualización. El comando `sync_fleet` lo hace para todos los clientes. Contrato de la API en [docs/integrations/lorry-control-center-fleet.md](docs/integrations/lorry-control-center-fleet.md).
- **Preliquidación mensual.** Km por GPS (integración por proveedor) o por archivo .csv/.xlsx con plantilla. Marca los vehículos cuyos km no tienen sentido: sin datos, odómetro que retrocede, promedio o pico diario sobre el límite, sin movimiento, desviación frente al histórico o al contrato, días sin señal, odómetro que no coincide con el cierre anterior y placas fuera de la flota. Cada alerta se valida, ajusta o excluye con motivo.
- **Aprobación.** Enviar → Finanzas aprueba o devuelve (otra persona distinta de quien envía) → los valores quedan congelados y se emite el evento [`billing.preliquidation_approved`](docs/events/billing.preliquidation_approved.v1.md) para la factura electrónica. Se puede reabrir con motivo.
- **Desglose para el cliente.** Cada preliquidación descarga un Excel con los km de cada vehículo por línea, sus neumáticos, el total de km, la tarifa de la fila aplicada y el valor a facturar (con las fórmulas a la vista), el promedio de la flota, los ajustes de take or pay y los totales de la factura. Se congela al aprobar; antes sale como borrador. Ya aprobada, «Enviar Al Cliente» lo manda por correo a los contactos de facturación y cartera del cliente (editables, con mensaje opcional) y queda en el historial.
- **Cierre mensual automático.** El comando `close_periods`, programado a diario, prepara cada mes al día siguiente del corte de cada cliente activo: abre la preliquidación, trae la flota de Lorry Control Center y los km del GPS, y la deja en borrador con una tarjeta «Cierre Automático» que dice qué hizo y qué falta (cargar el archivo de km, revisar alertas). Envía a Finanzas un resumen por correo con el enlace a cada preliquidación. Nunca toca una preliquidación en aprobación o aprobada ni reemplaza km que una persona ya cargó, y prepara cada mes una sola vez.

## Cómo se calcula la factura

1. km-llanta de cada vehículo = km recorridos × llantas del vehículo.
2. **Km promedio de la flota** = Σ km-llanta ÷ total de llantas de la flota (los vehículos que no recorrieron cuentan con 0 km).
3. Ese promedio elige **una sola fila** de la tabla: el mayor escalón que no supera el promedio (por debajo de la tabla se usa la primera fila; por encima, la última).
4. Cada línea (medida y tipo) factura sus km-llanta × su tarifa en esa fila. Cada vehículo cuenta solo los km que recorrió: no hay mínimo por vehículo, y uno que no recorrió no suma km. Cabezote y remolque son dos vehículos, cada uno con sus llantas.
5. **Take or pay.** Si el cliente tiene un promedio mínimo de flota pactado y el promedio del mes queda por debajo, se factura como si cada llanta hubiera recorrido el mínimo: la fila es la del mínimo y cada línea cobra sus llantas × el mínimo. Ejemplo: 40 llantas (8 originales y 32 reencauchadas), mínimo 4.000 km y promedio real 3.000 km → se cobran 8 × 4.000 km-llanta con la tarifa original de la fila 4.000 y 32 × 4.000 con la de reencauche de esa fila.
6. IVA sobre la parte CPK; en el esquema preferencial la porción de software va sin IVA. Retención en la fuente, ReteICA y ReteIVA según el cliente.

## Estructura

```
backend/billing/                 App Django: modelos, motor de cálculo (engine.py), servicios, API REST, pruebas
frontend/src/modules/billing/    Pantallas Next.js (clientes, ficha, facturación del mes, preliquidación)
frontend/src/app/clients|billing Rutas de ejemplo (App Router)
docs/events/                     Contrato del evento para la factura electrónica
docs/integrations/               Contrato de la API de flota que expone Lorry Control Center
```

## Dependencias

Se instala sobre el proyecto del cotizador ([Lorry2031/Cotizador](https://github.com/Lorry2031/Cotizador)), del que usa:

- Backend: la app `quoting` (ofertas aceptadas, `IntegrationEvent` como outbox, reloj y validación de NIT). Django 5.2 y Django REST Framework con autenticación por token.
- Frontend: `modules/quoting` (cliente de API, formatos de cifras, fuentes y estilos) y el sistema de diseño `lorry-ui`. Next.js 15.5 y React 19.

## Integración

### Backend

1. Copiar `backend/billing/` y agregar `"billing"` a `INSTALLED_APPS` después de `"quoting"`.
2. Rutas: `path("api/billing/", include("billing.urls"))`.
3. `python manage.py migrate billing` (incluye la migración 0002, con el código del cliente en Lorry Control Center).
4. Permisos (asignarlos al grupo Finanzas):
   - `billing.activate_billing`: iniciar la facturación de un cliente, suspender, reactivar o terminar.
   - `billing.approve_preliquidation`: aprobar, devolver o reabrir preliquidaciones.
   - Cualquier usuario autenticado edita clientes, carga km y envía a aprobación.
5. Configuración opcional:
   ```python
   BILLING = {
       "GPS_PROVIDER": "lorry.gps.Provider",  # subclase de billing.gps.GpsProvider; None = cargar el reporte del GPS
       "SEPARATE_APPROVER": True,              # quien envía no puede aprobar
       "MAX_UPLOAD_MB": 5,                     # archivos de km y de flota
   }
   ```
   La flota viene de Lorry Control Center:
   ```python
   BILLING = {
       "FLEET_PROVIDER": "billing.fleet.LorryControlCenterProvider",
       "LORRY_CONTROL_CENTER": {"BASE_URL": "https://app.lorry.la/api", "TOKEN": os.environ["LCC_API_TOKEN"]},
   }
   ```
   Lorry Control Center debe exponer `GET {BASE_URL}/billing/fleet/?taxId=...` según [el contrato](docs/integrations/lorry-control-center-fleet.md). Si facturación corre dentro del mismo proyecto Django, basta un proveedor que lea los modelos de flota directamente (subclase de `billing.fleet.FleetProvider`). Programar `python manage.py sync_fleet` (por ejemplo, a diario o antes de cada corte). `billing.fleet.SimulatedFleetProvider` es solo para desarrollo.
   El desglose se envía con el correo de Django (`EMAIL_BACKEND`, `DEFAULT_FROM_EMAIL`). Opcional: `"BREAKDOWN_CC": ["facturacion@lorry.la"]` para copias y `"BREAKDOWN_REPLY_TO": "cartera@lorry.la"` para las respuestas del cliente. El Excel se escribe con la biblioteca estándar, sin openpyxl.
   Cierre mensual: programar `python manage.py close_periods` a diario (por ejemplo, a las 6:00). Opciones: `"CLOSE_DELAY_DAYS": 1` (días después del corte), `"CLOSE_NOTIFY": ["finanzas@lorry.la"]` (quién recibe el resumen) y `"CLOSE_APP_URL": "https://app.lorry.la/billing"` (enlace a cada preliquidación). `--dry-run` muestra lo que haría sin cambiar nada; `--client <id>` y `--date AAAA-MM-DD` limitan la corrida.
   El proveedor GPS implementa `fetch(client, plates, date_from, date_to)` y devuelve un dict por placa: `plate`, `km` y, opcionalmente, `days` (con datos), `noSignalDays` y `maxDayKm`. `billing.gps.SimulatedProvider` genera datos de prueba con anomalías; úsalo solo en desarrollo.

### Frontend

1. Copiar `frontend/src/modules/billing/` y las rutas `frontend/src/app/clients/` y `frontend/src/app/billing/`.
2. Reemplazar `BillingDemoProvider` por el proveedor de la plataforma, que pasa el token de la sesión:
   ```tsx
   <BillingProvider baseUrl="/api/billing" getToken={() => session.token} onUnauthorized={goToLogin}>
     {children}
   </BillingProvider>
   ```
   Si las rutas viven en otro lugar, pasar `clientsPath` y `billingPath`.
3. En desarrollo local, agregar a `next.config.ts` el proxy `{ source: '/api/billing/:path*/', destination: `${BACKEND}/api/billing/:path*/` }`.

## API

Todo bajo `/api/billing/`, con JSON en camelCase y control de versión optimista (`version`; si otra persona guardó antes, responde 409).

| Ruta | Uso |
|---|---|
| `me/` | Permisos del usuario |
| `clients/`, `clients/<id>/` | Listar, crear, ver y editar clientes |
| `clients/from-quote/` | Ofertas aceptadas sin cliente; crear cliente desde una |
| `clients/<id>/vehicles/` (`template/`, `upload/`) | Flota por vehículo, plantilla y lectura de archivo |
| `clients/<id>/vehicles/lcc/` | Flota según Lorry Control Center, con los cambios frente a la guardada (no guarda) |
| `clients/<id>/activate/`, `status/`, `history/` | Iniciar facturación, cambiar estado, historial |
| `periods/?period=YYYY-MM` | Facturación del mes por cliente |
| `preliquidations/` | Abrir la preliquidación de un cliente y periodo |
| `preliquidations/<id>/` (`gps/`, `upload/`, `template/`, `readings/`) | Ver, traer km del GPS, cargar archivo, plantilla, revisión |
| `preliquidations/<id>/` (`submit/`, `approve/`, `return/`, `reopen/`) | Flujo de aprobación |
| `preliquidations/<id>/breakdown/` | Excel con el desglose de la factura (borrador si no está aprobada) |
| `preliquidations/<id>/breakdown/send/` | Enviar el desglose al cliente por correo (solo aprobadas) |

## Desarrollo local

```bash
cd backend
python manage.py migrate
python manage.py seed_demo           # usuarios y tokens (cotizador)
python manage.py seed_billing_demo   # dos clientes activos de ejemplo y un archivo de km con anomalías
python manage.py test billing        # 64 pruebas
```

Abrir `http://localhost:3000/clients` y `http://localhost:3000/billing`. Enviar a aprobación con el usuario `comercial` y aprobar con `finanzas`.
