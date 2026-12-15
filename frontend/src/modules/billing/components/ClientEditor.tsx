'use client';
// A client's commercial conditions: everything needed to start billing.
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useBilling } from '../api';
import { dateTime, dec2, int, money } from '../../quoting/format';
import { CLIENT_STATUS, CLIENT_STATUS_CLASS, CUTOFFS, KINDS, KM_SOURCES, SCHEMES, day, periodLabel } from '../labels';
import type { BillingUser, ClientConditions, ClientDetail, ContactRole, HistoryEvent, TariffLine } from '../types';
import { Checklist, InvoiceLines, Message, Ring, Shell } from './common';
import VehicleEditor from './VehicleEditor';

const BLANK_CONTACT = { name: '', title: '', phone: '', email: '' };
const BLANK: ClientConditions = {
  name: '', taxId: '', lccClientId: '', city: '', address: '', sector: '', contractSignedOn: null,
  contacts: { operations: { ...BLANK_CONTACT }, billing: { ...BLANK_CONTACT }, collections: { ...BLANK_CONTACT } },
  scheme: 'standard', softwarePct: 20, financeApprovedScheme: false, vatRate: 19, kmSource: 'gps', startDate: null,
  termMonths: 36, renewalMonths: 12, noticeDays: 30, ipcMonth: 1, cutoff: 'end', invoiceDays: 10, paymentDays: 30,
  suspensionDays: 40, reinstallFee: 300000, gpsPenalty: 450000, penaltyPct: 2.5, takeOrPayKm: 0,
  kmFrom: 2000, kmTo: 10000, kmStep: 1000, maxKmPerDay: 900, deviationPct: 40, noSignalDays: 3,
  invoiceEmail: '', poRequired: false, poNumber: '', costCenter: '', withholdingPct: 4, icaPerMille: 0,
  vatWithholdingPct: 0, invoiceNotes: '', lines: [],
};
const KEYS = Object.keys(BLANK) as (keyof ClientConditions)[];
const ROLES: [ContactRole, string, string][] = [
  ['operations', 'Encargado de la operación', 'Interlocutor de Lorry en el día a día (exigido por el contrato).'],
  ['billing', 'Facturación', 'Recibe y radica la factura.'],
  ['collections', 'Cartera', 'Gestiona los pagos.'],
];
const SECTORS = ['Carga', 'Pasajeros', 'Distribución', 'Minería', 'Construcción', 'Agroindustria', 'Otro'];
const TABS = [['general', 'General'], ['conditions', 'Condiciones'], ['tariffs', 'Tarifas Y Flota'], ['vehicles', 'Vehículos'],
  ['invoice', 'Factura Electrónica'], ['history', 'Historial']] as const;
type Tab = typeof TABS[number][0];

function pick(d: ClientDetail): ClientConditions {
  const out = {} as Record<string, unknown>;
  KEYS.forEach(k => { out[k] = (d as unknown as Record<string, unknown>)[k]; });
  return JSON.parse(JSON.stringify(out));
}

function steps(c: ClientConditions): number[] {
  const lo = Math.min(c.kmFrom, c.kmTo), hi = Math.max(c.kmFrom, c.kmTo), s = c.kmStep > 0 ? c.kmStep : 1000, out: number[] = [];
  if (!(lo > 0)) return out;
  for (let k = lo; k <= hi && out.length < 200; k += s) out.push(k);
  return out;
}

export default function ClientEditor({ id }: { id: number | null }) {
  const { api, clientsPath, billingPath } = useBilling();
  const [detail, setDetail] = useState<ClientDetail | null>(null);
  const [form, setForm] = useState<ClientConditions>(BLANK);
  const [dirty, setDirty] = useState(false);
  const [tab, setTab] = useState<Tab>('general');
  const [me, setMe] = useState<BillingUser | null>(null);
  const [msg, setMsg] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [history, setHistory] = useState<HistoryEvent[] | null>(null);

  const load = useCallback((d: ClientDetail) => { setDetail(d); setForm(pick(d)); setDirty(false); }, []);
  useEffect(() => { api.me().then(setMe).catch(() => {}); }, [api]);
  useEffect(() => {
    if (id) api.client(id).then(load).catch(e => setMsg({ kind: 'err', text: e.message }));
  }, [api, id, load]);
  useEffect(() => {
    if (tab === 'history' && id) api.history(id).then(setHistory).catch(() => {});
  }, [api, id, tab, detail?.version]);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (dirty) e.preventDefault(); };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  const set = <K extends keyof ClientConditions>(k: K, v: ClientConditions[K]) => { setForm(f => ({ ...f, [k]: v })); setDirty(true); };
  const setContact = (role: ContactRole, k: string, v: string) => {
    setForm(f => ({ ...f, contacts: { ...f.contacts, [role]: { ...f.contacts[role], [k]: v } } })); setDirty(true);
  };
  const setLine = (i: number, patch: Partial<TariffLine>) => {
    setForm(f => ({ ...f, lines: f.lines.map((l, j) => (j === i ? { ...l, ...patch } : l)) })); setDirty(true);
  };

  const locked = detail?.status === 'terminated';
  const active = detail?.status === 'active';

  async function save() {
    setBusy(true); setMsg(null);
    try {
      if (id && detail) {
        load(await api.updateClient(id, { ...form, version: detail.version }));
        setMsg({ kind: 'ok', text: 'Cambios guardados.' });
      } else {
        const c = await api.createClient(form);
        window.location.href = `${clientsPath}/${c.id}`;
      }
    } catch (e) { setMsg({ kind: 'err', text: (e as Error).message }); }
    finally { setBusy(false); }
  }

  async function act(fn: () => Promise<ClientDetail>, ok: string) {
    if (dirty) { setMsg({ kind: 'err', text: 'Guarda los cambios antes de continuar.' }); return; }
    setBusy(true); setMsg(null);
    try { load(await fn()); setMsg({ kind: 'ok', text: ok }); }
    catch (e) { setMsg({ kind: 'err', text: (e as Error).message }); }
    finally { setBusy(false); }
  }

  function changeStatus(status: string, label: string) {
    if (!detail) return;
    const note = status === 'review' ? '' : window.prompt(`Motivo para ${label.toLowerCase()}:`) ?? null;
    if (note === null) return;
    act(() => api.setStatus(detail.id, status, detail.version, note), `Estado actualizado: ${label}.`);
  }

  const ks = useMemo(() => steps(form), [form]);
  const fleet = useMemo(() => {
    const tires = form.lines.reduce((s, l) => s + (+l.tires || 0), 0);
    const km = form.lines.reduce((s, l) => s + (+l.tires || 0) * (+l.kmPerMonth || 0), 0);
    const avg = tires ? km / tires : 0;
    const minimum = +form.takeOrPayKm || 0;
    const takeOrPay = minimum > 0 && tires > 0 && avg < minimum;
    const base = takeOrPay ? minimum : avg;
    let row: number | null = null;
    if ((km > 0 || takeOrPay) && ks.length) { row = ks[0]; ks.forEach(k => { if (k <= base) row = k; }); }
    return { tires, avg, row, takeOrPay, minimum };
  }, [form.lines, form.takeOrPayKm, ks]);

  if (id && !detail) return <Shell section="clients"><Message msg={msg} />{!msg && <p className="lq-empty">Cargando…</p>}</Shell>;

  const title = form.name || (id ? 'Cliente' : 'Nuevo Cliente');
  return (
    <Shell section="clients">
      <header className="lr-head">
        <div>
          <a className="lr-back" href={clientsPath}>‹ Clientes</a>
          <div className="lr-head-l">
            <h1 className="lr-title">{title}</h1>
            {detail && <span className={CLIENT_STATUS_CLASS[detail.status]}>{CLIENT_STATUS[detail.status]}</span>}
          </div>
          <div className="lr-crumb">{[form.taxId && `NIT ${form.taxId}`, form.city, detail?.quote && `Oferta ${detail.quote.number}`].filter(Boolean).join(' · ') || 'Completa la información general del cliente'}</div>
        </div>
        <div className="lq-head-actions">
          {detail && active && <a className="lr-btn" href={billingPath}>Ver Facturación</a>}
          <button type="button" className="lr-btn lr-btn-solid" onClick={save} disabled={busy || locked || (!!id && !dirty)}>{busy ? 'Guardando…' : id ? (dirty ? 'Guardar Cambios' : 'Guardado') : 'Crear Cliente'}</button>
        </div>
      </header>
      <Message msg={msg} />

      <div className="lb-split">
        <div className="lq-main">
          <div className="lr-tabs" role="tablist" aria-label="Secciones del cliente">
            {TABS.filter(([k]) => id || (k !== 'vehicles' && k !== 'history')).map(([k, label]) => (
              <button key={k} type="button" role="tab" className="lr-tab" aria-selected={tab === k} onClick={() => setTab(k)}>{label}</button>
            ))}
          </div>

          <fieldset disabled={locked} className="lq-form">
            {tab === 'general' && <>
              <section className="lr-card">
                <h2 className="lr-card-title">Datos Del Cliente</h2>
                <div className="lb-grid">
                  <Text label="Razón social" value={form.name} onChange={v => set('name', v)} />
                  <Text label="NIT" help="Con dígito de verificación" value={form.taxId} onChange={v => set('taxId', v)} disabled={active} />
                  <Text label="Código en Lorry Control Center" help="Opcional: si se deja vacío, la flota se busca por NIT" value={form.lccClientId} onChange={v => set('lccClientId', v)} />
                  <Text label="Ciudad" value={form.city} onChange={v => set('city', v)} />
                  <Text label="Dirección" value={form.address} onChange={v => set('address', v)} />
                  <Select label="Sector" value={form.sector} onChange={v => set('sector', v)} options={[['', 'Selecciona'], ...SECTORS.map(s => [s, s] as [string, string])]} />
                  <DateField label="Firma del contrato" value={form.contractSignedOn} onChange={v => set('contractSignedOn', v)} />
                </div>
              </section>
              <section className="lr-card">
                <h2 className="lr-card-title">Contactos</h2>
                {ROLES.map(([role, label, help]) => (
                  <div key={role} className="lq-fields">
                    <div className="lb-section-title">{label}</div>
                    <p className="lq-note">{help}</p>
                    <div className="lb-grid">
                      <Text label="Nombre" value={form.contacts[role].name} onChange={v => setContact(role, 'name', v)} />
                      <Text label="Cargo" value={form.contacts[role].title} onChange={v => setContact(role, 'title', v)} />
                      <Text label="Teléfono" type="tel" value={form.contacts[role].phone} onChange={v => setContact(role, 'phone', v)} />
                      <Text label="Correo" type="email" value={form.contacts[role].email} onChange={v => setContact(role, 'email', v)} />
                    </div>
                  </div>
                ))}
              </section>
            </>}

            {tab === 'conditions' && <>
              <section className="lr-card">
                <h2 className="lr-card-title">Esquema De Facturación</h2>
                <div className="lb-grid">
                  <Select label="Esquema" value={form.scheme} onChange={v => set('scheme', v as ClientConditions['scheme'])} options={Object.entries(SCHEMES)} />
                  {form.scheme === 'preferential' && <>
                    <Num label="Porción de software sin IVA" unit="%" value={form.softwarePct} onChange={v => set('softwarePct', v)} />
                    <Check label="Finanzas aprobó el esquema preferencial" value={form.financeApprovedScheme} onChange={v => set('financeApprovedScheme', v)} />
                  </>}
                  <Num label="IVA" unit="%" value={form.vatRate} onChange={v => set('vatRate', v)} />
                  <Select label="Fuente de los kilómetros" value={form.kmSource} onChange={v => set('kmSource', v as ClientConditions['kmSource'])} options={Object.entries(KM_SOURCES)} />
                </div>
                <p className="lq-note">Con GPS integrado, los km se traen de la plataforma GPS. Con reporte del cliente o inspección se cargan con el archivo de km de cada mes.</p>
              </section>
              <section className="lr-card">
                <h2 className="lr-card-title">Vigencia Y Ciclo</h2>
                <div className="lb-grid">
                  <DateField label="Inicio del servicio" help="Fecha de la inspección inicial" value={form.startDate} onChange={v => set('startDate', v)} disabled={active} />
                  <Num label="Plazo" unit="meses" value={form.termMonths} onChange={v => set('termMonths', v)} />
                  <Num label="Prórroga automática" unit="meses" value={form.renewalMonths} onChange={v => set('renewalMonths', v)} />
                  <Num label="Preaviso de terminación" unit="días" value={form.noticeDays} onChange={v => set('noticeDays', v)} />
                  <Select label="Mes de ajuste por IPC" value={String(form.ipcMonth)} onChange={v => set('ipcMonth', +v)} options={['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre'].map((m, i) => [String(i + 1), m])} />
                  <Select label="Corte de facturación" value={form.cutoff} onChange={v => set('cutoff', v as ClientConditions['cutoff'])} options={Object.entries(CUTOFFS)} disabled={active} />
                  <Num label="Emisión después del corte" unit="días" value={form.invoiceDays} onChange={v => set('invoiceDays', v)} />
                  <Num label="Plazo de pago" unit="días" value={form.paymentDays} onChange={v => set('paymentDays', v)} />
                  <Num label="Suspensión por mora" unit="días" value={form.suspensionDays} onChange={v => set('suspensionDays', v)} />
                </div>
                <p className="lq-note">Mes vencido: cada factura cobra los km del periodo que termina en el corte.{active && ' Con la facturación activa no se cambian el NIT, el inicio ni el corte.'}</p>
              </section>
              <section className="lr-card">
                <h2 className="lr-card-title">Cargos Y Penalidades</h2>
                <div className="lb-grid">
                  <Num label="Reinstalación del servicio" unit="$" value={form.reinstallFee} onChange={v => set('reinstallFee', v)} />
                  <Num label="Multa por GPS desconectado" unit="$" value={form.gpsPenalty} onChange={v => set('gpsPenalty', v)} />
                  <Num label="Cláusula penal" unit="%" value={form.penaltyPct} onChange={v => set('penaltyPct', v)} />
                  <Num label="Promedio mínimo de la flota (take or pay)" unit="km/llanta" value={form.takeOrPayKm} onChange={v => set('takeOrPayKm', v)} />
                </div>
                <p className="lq-note">Take or pay: si el km promedio de la flota en el mes queda por debajo de este mínimo, se factura como si cada llanta hubiera recorrido el mínimo, con la tarifa de su fila. No hay mínimo por vehículo: un vehículo que no recorrió no suma km. 0 = sin mínimo.</p>
              </section>
              <section className="lr-card">
                <h2 className="lr-card-title">Validación De Kilómetros</h2>
                <div className="lb-grid">
                  <Num label="Máximo de km por día" unit="km" value={form.maxKmPerDay} onChange={v => set('maxKmPerDay', v)} />
                  <Num label="Desviación permitida" unit="%" value={form.deviationPct} onChange={v => set('deviationPct', v)} />
                  <Num label="Días sin señal tolerados" unit="días" value={form.noSignalDays} onChange={v => set('noSignalDays', v)} />
                </div>
                <p className="lq-note">En la preliquidación se marcan los vehículos que superan estos límites o se desvían de su histórico (o del contrato, si aún no hay histórico).</p>
              </section>
            </>}

            {tab === 'tariffs' && <>
              <section className="lr-card">
                <div className="lq-card-head"><h2 className="lr-card-title">Flota En El Servicio</h2>
                  <button type="button" className="lr-btn" onClick={() => set('lines', [...form.lines, { size: '', kind: 'original', tires: 0, kmPerMonth: 0, rates: {} }])}>Agregar Línea</button></div>
                <p className="lq-card-sub">Cada línea es una columna de la tabla de tarifas (medida y tipo, o la flota completa si la oferta tenía una sola columna).</p>
                <div className="lr-table-wrap">
                  <table className="lr-table">
                    <thead><tr><th>Medida</th><th>Tipo</th><th className="lr-num">Llantas</th><th className="lr-num">Km prom./mes</th><th></th></tr></thead>
                    <tbody>{form.lines.length === 0 ? <tr><td colSpan={5} className="lq-empty">Sin líneas. Agrega cada medida con su tipo.</td></tr>
                      : form.lines.map((l, i) => (
                        <tr key={l.id ?? `n${i}`}>
                          <td><div className="lq-control"><input type="text" aria-label="Medida" placeholder="295/80R22.5" value={l.size} onChange={e => setLine(i, { size: e.target.value })} /></div></td>
                          <td><div className="lq-control"><select aria-label="Tipo" value={l.kind} onChange={e => setLine(i, { kind: e.target.value as TariffLine['kind'] })}>{Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></div></td>
                          <td><div className="lq-control"><input type="number" min={0} aria-label="Llantas" value={l.tires} onChange={e => setLine(i, { tires: +e.target.value })} /></div></td>
                          <td><div className="lq-control"><input type="number" min={0} step={100} aria-label="Km promedio al mes" value={l.kmPerMonth} onChange={e => setLine(i, { kmPerMonth: +e.target.value })} /></div></td>
                          <td><button type="button" className="lr-link" onClick={() => set('lines', form.lines.filter((_, j) => j !== i))}>Eliminar</button></td>
                        </tr>))}
                    </tbody>
                  </table>
                </div>
              </section>
              <section className="lr-card">
                <h2 className="lr-card-title">Tabla De Tarifas</h2>
                <div className="lb-grid">
                  <Num label="Km desde" unit="km" value={form.kmFrom} onChange={v => set('kmFrom', v)} />
                  <Num label="Km hasta" unit="km" value={form.kmTo} onChange={v => set('kmTo', v)} />
                  <Num label="Saltos de" unit="km" value={form.kmStep} onChange={v => set('kmStep', v)} />
                </div>
                <div className="lb-fleet">
                  <div><span>Km promedio de la flota (contrato)</span><b>{fleet.avg ? `${int(fleet.avg)} km/llanta` : '—'}</b>
                    <small>Suma de (llantas × km) de cada línea ÷ {int(fleet.tires)} llantas. Cada mes se usa el promedio real de la flota.
                      {fleet.takeOrPay && ` Está por debajo del mínimo de ${int(fleet.minimum)} km/llanta: se factura el mínimo (take or pay).`}</small></div>
                  <div><span>Fila aplicada</span><b>{fleet.row != null ? `${int(fleet.row)} km` : '—'}</b></div>
                </div>
                <p className="lq-note">Tarifa por km-llanta antes de IVA. Por debajo de {int(ks[0] ?? 0)} km se cobra la primera fila y por encima de {int(ks[ks.length - 1] ?? 0)} km la última. Todas las líneas usan la misma fila: la del km promedio de la flota.</p>
                <div className="lr-table-wrap lb-rates">
                  <table className="lr-table">
                    <thead><tr><th>Km/mes por llanta</th>{form.lines.map((l, i) => <th key={i} className="lr-num">{l.size || 'Flota'} {l.kind ? KINDS[l.kind] : ''}</th>)}</tr></thead>
                    <tbody>{ks.map(k => (
                      <tr key={k} className={fleet.row === k ? 'lb-row-on' : ''}>
                        <td>{int(k)}</td>
                        {form.lines.map((l, i) => {
                          const v = l.rates[String(k)];
                          return <td key={i} className={`lr-num ${l.tires > 0 && !(v && v > 0) ? 'lb-missing' : ''}`}>
                            <div className="lq-control"><input type="number" min={0} step="0.01" aria-label={`Tarifa ${int(k)} km, línea ${i + 1}`} value={v ?? ''}
                              onChange={e => setLine(i, { rates: { ...l.rates, [String(k)]: e.target.value === '' ? null : +e.target.value } })} /></div></td>;
                        })}
                      </tr>))}
                    </tbody>
                  </table>
                </div>
              </section>
            </>}

            {tab === 'vehicles' && detail && (
              <VehicleEditor client={detail} blocked={dirty ? 'Guarda los cambios de la ficha antes de editar la flota.' : ''}
                onSaved={() => api.client(detail.id).then(load)} />
            )}

            {tab === 'invoice' && (
              <section className="lr-card">
                <h2 className="lr-card-title">Factura Electrónica</h2>
                <div className="lb-grid">
                  <Text label="Correo de recepción (DIAN)" type="email" value={form.invoiceEmail} onChange={v => set('invoiceEmail', v)} />
                  <Check label="Exige orden de compra" value={form.poRequired} onChange={v => set('poRequired', v)} />
                  {form.poRequired && <Text label="Número de orden de compra" value={form.poNumber} onChange={v => set('poNumber', v)} />}
                  <Text label="Centro de costos" value={form.costCenter} onChange={v => set('costCenter', v)} />
                  <Num label="Retención en la fuente" unit="%" value={form.withholdingPct} onChange={v => set('withholdingPct', v)} />
                  <Num label="ReteICA" unit="‰" value={form.icaPerMille} onChange={v => set('icaPerMille', v)} />
                  <Num label="ReteIVA" unit="% IVA" value={form.vatWithholdingPct} onChange={v => set('vatWithholdingPct', v)} />
                </div>
                <label className="lq-stack"><span className="lq-label">Observaciones para la factura</span>
                  <div className="lq-control"><textarea rows={3} value={form.invoiceNotes} onChange={e => set('invoiceNotes', e.target.value)} /></div></label>
              </section>
            )}

            {tab === 'history' && (
              <section className="lr-card">
                <h2 className="lr-card-title">Historial</h2>
                {history === null ? <p className="lq-empty">Cargando…</p> : (
                  <ul className="lb-history">{history.map(h => (
                    <li key={h.id}><time>{dateTime(h.at)}{h.user && ` · ${h.user}`}{h.period && ` · ${periodLabel(h.period)}`}</time>{h.message}</li>))}
                  </ul>)}
              </section>
            )}
          </fieldset>
        </div>

        <aside className="lb-aside">
          {detail ? <>
            <section className="lr-card" aria-labelledby="ready">
              <h2 className="lr-card-title" id="ready">Listo Para Facturar</h2>
              <div className="lb-progress"><Ring value={detail.readiness.ok / detail.readiness.total} />
                <div><b>{detail.readiness.ok} de {detail.readiness.total}</b><div className="lq-help">{detail.readiness.ready ? 'Condiciones completas' : 'Condiciones pendientes'}</div></div></div>
              <Checklist checks={detail.readiness.checks} warnings={detail.readiness.warnings} />
              {dirty && <p className="lq-note">La lista se actualiza al guardar.</p>}
              {active ? <p className="lq-note">Factura desde el {day(detail.billingStartedOn)}{detail.activatedBy && ` · inició ${detail.activatedBy}`}.</p>
                : (detail.status === 'draft' || detail.status === 'review') && <>
                  <button type="button" className="lr-btn lr-btn-solid" disabled={busy || dirty || !detail.readiness.ready || !me?.canActivate}
                    onClick={() => act(() => api.activate(detail.id, detail.version), 'Facturación iniciada.')}>Iniciar Facturación</button>
                  <p className="lq-note">{!me?.canActivate ? 'Solo quien administra la facturación puede iniciarla.' : detail.readiness.ready ? 'El cliente pasará a Facturando.' : 'Completa los puntos pendientes para habilitar el inicio.'}</p>
                </>}
              <div className="lq-inline">
                {detail.status === 'draft' && <button type="button" className="lr-link" onClick={() => changeStatus('review', 'En revisión')}>Enviar A Revisión</button>}
                {me?.canActivate && detail.status === 'active' && <button type="button" className="lr-link" onClick={() => changeStatus('suspended', 'Suspender')}>Suspender</button>}
                {me?.canActivate && detail.status === 'suspended' && <button type="button" className="lr-link" onClick={() => changeStatus('active', 'Reactivar')}>Reactivar</button>}
                {me?.canActivate && detail.status !== 'terminated' && <button type="button" className="lr-link" onClick={() => changeStatus('terminated', 'Terminar')}>Terminar Contrato</button>}
              </div>
            </section>
            <section className="lr-card" aria-labelledby="est">
              <h2 className="lr-card-title" id="est">Factura Mensual Estimada</h2>
              <div className="lb-inv-head"><b>{money(detail.estimate.total)}</b>
                <span>{detail.estimate.tires ? `${int(detail.estimate.tires)} llantas · ${int(detail.estimate.fleetAvgKm)} km/llanta · fila ${detail.estimate.tableRow != null ? int(detail.estimate.tableRow) : '—'}` : 'Sin flota con tarifa'}{detail.estimate.takeOrPay ? ` · take or pay ${int(detail.estimate.takeOrPayKm ?? 0)} km` : ''}{detail.estimate.missingRates ? ' · faltan tarifas' : ''}</span></div>
              <InvoiceLines a={detail.estimate} scheme={detail.scheme} vatRate={detail.vatRate} withholdingPct={detail.withholdingPct}
                icaPerMille={detail.icaPerMille} vatWithholdingPct={detail.vatWithholdingPct} softwareShare={detail.scheme === 'preferential' ? detail.softwarePct / 100 : 0} />
              {detail.firstPeriod && <div className="lb-dates">
                <div>Primer periodo<b>{day(detail.firstPeriod.from)} – {day(detail.firstPeriod.to)}</b></div>
                <div>Emisión<b>{day(detail.firstPeriod.issue)}</b></div><div>Vence<b>{day(detail.firstPeriod.due)}</b></div></div>}
              <p className="lq-note">Con los km contratados. La factura real sale de la preliquidación de cada mes.{detail.scheme === 'preferential' && ` Software ${dec2(detail.softwarePct)}% sin IVA.`}</p>
            </section>
          </> : (
            <section className="lr-card"><h2 className="lr-card-title">Nuevo Cliente</h2>
              <p className="lq-card-sub">Si el cliente aceptó una oferta del cotizador, créalo desde la lista de clientes: así trae la tabla de tarifas aceptada.</p></section>
          )}
        </aside>
      </div>
    </Shell>
  );
}

/* ---------- fields ---------- */
function Labeled({ label, help, children }: { label: string; help?: string; children: ReactNode }) {
  return <label className="lq-stack"><span className="lq-label">{label}</span>{children}{help && <small className="lq-help">{help}</small>}</label>;
}
function Text({ label, help, value, onChange, type = 'text', disabled }: { label: string; help?: string; value: string; onChange: (v: string) => void; type?: string; disabled?: boolean }) {
  return <Labeled label={label} help={help}><div className="lq-control"><input type={type} value={value ?? ''} disabled={disabled} onChange={e => onChange(e.target.value)} /></div></Labeled>;
}
function Num({ label, unit, value, onChange }: { label: string; unit?: string; value: number; onChange: (v: number) => void }) {
  return <Labeled label={label}><div className="lq-control"><input type="number" min={0} step="any" value={value ?? ''} onChange={e => onChange(e.target.value === '' ? 0 : +e.target.value)} />{unit && <span className="u">{unit}</span>}</div></Labeled>;
}
function DateField({ label, help, value, onChange, disabled }: { label: string; help?: string; value: string | null; onChange: (v: string | null) => void; disabled?: boolean }) {
  return <Labeled label={label} help={help}><div className="lq-control"><input type="date" value={value ?? ''} disabled={disabled} onChange={e => onChange(e.target.value || null)} /></div></Labeled>;
}
function Select({ label, value, onChange, options, disabled }: { label: string; value: string; onChange: (v: string) => void; options: [string, string][]; disabled?: boolean }) {
  return <Labeled label={label}><div className="lq-control"><select value={value} disabled={disabled} onChange={e => onChange(e.target.value)}>{options.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></div></Labeled>;
}
function Check({ label, value, onChange }: { label: string; value: boolean; onChange: (v: boolean) => void }) {
  return <label className="lq-check" style={{ alignSelf: 'end' }}><input type="checkbox" checked={value} onChange={e => onChange(e.target.checked)} />{label}</label>;
}

