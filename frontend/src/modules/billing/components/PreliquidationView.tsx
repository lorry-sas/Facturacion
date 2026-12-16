'use client';
// Preliquidation of a client's month: load km (GPS or file), review the vehicles whose km do not make sense,
// and send the amounts for approval before the electronic invoice.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useBilling } from '../api';
import { dateTime, dec2, download, int, money } from '../../quoting/format';
import { ACTIONS, KM_SOURCES, PRELIQ_STATUS_CLASS, day, periodLabel } from '../labels';
import type { Preliquidation, PreliqRow, ReadingAction, ReadingChange } from '../types';
import { Checklist, InvoiceLines, Message, Shell } from './common';

type Filter = 'all' | 'alerts' | 'pending' | 'actions' | 'ok';
type Draft = { action: ReadingAction; reason: string; adjustedKm: string };

export default function PreliquidationView({ id }: { id: number }) {
  const { api, billingPath, clientsPath } = useBilling();
  const [p, setP] = useState<Preliquidation | null>(null);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [filter, setFilter] = useState<Filter>('alerts');
  const [q, setQ] = useState('');
  const [focus, setFocus] = useState('');
  const [msg, setMsg] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);
  const [busy, setBusy] = useState('');
  const [drag, setDrag] = useState(false);
  const [sendTo, setSendTo] = useState<string | null>(null);
  const [sendNote, setSendNote] = useState('');
  const fileRef = useRef<HTMLInputElement>(null);
  const dirty = Object.keys(drafts).length > 0;

  const load = useCallback((x: Preliquidation) => { setP(x); setDrafts({}); }, []);
  useEffect(() => { api.preliquidation(id).then(load).catch(e => setMsg({ kind: 'err', text: e.message })); }, [api, id, load]);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (dirty) e.preventDefault(); };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  async function run(label: string, fn: () => Promise<Preliquidation>, ok: string) {
    setBusy(label); setMsg(null);
    try { load(await fn()); setMsg({ kind: 'ok', text: ok }); }
    catch (e) { setMsg({ kind: 'err', text: (e as Error).message }); }
    finally { setBusy(''); }
  }

  const rows = p?.rows ?? [];
  const shown = useMemo(() => rows.filter(r => {
    if (focus) return r.plate === focus;
    if (q && !r.plate.includes(q.toUpperCase())) return false;
    if (filter === 'alerts') return r.flags.length > 0;
    if (filter === 'pending') return r.pending;
    if (filter === 'actions') return r.action !== 'measured' || !!drafts[r.plate];
    if (filter === 'ok') return r.flags.length === 0;
    return true;
  }), [rows, filter, q, focus, drafts]);

  if (!p) return <Shell section="billing"><Message msg={msg} />{!msg && <p className="lq-empty">Cargando…</p>}</Shell>;

  const gps = p.source === 'gps';
  const a = p.amounts;
  const draftOf = (r: PreliqRow): Draft => drafts[r.plate] ?? {
    action: r.reading?.action ?? 'measured', reason: r.reading?.reason ?? '', adjustedKm: r.reading?.adjustedKm != null ? String(r.reading.adjustedKm) : '',
  };
  const setDraft = (r: PreliqRow, patch: Partial<Draft>) => setDrafts(d => ({ ...d, [r.plate]: { ...draftOf(r), ...patch } }));

  async function saveReview() {
    if (!p) return;
    const changes: ReadingChange[] = Object.entries(drafts).map(([plate, d]) => ({
      plate, action: d.action, reason: d.reason, adjustedKm: d.action === 'adjusted' && d.adjustedKm !== '' ? +d.adjustedKm : null,
    }));
    const missing = changes.filter(c => c.action !== 'measured' && !c.reason.trim());
    if (missing.length) { setMsg({ kind: 'err', text: `Escribe el motivo de ${missing.map(c => c.plate).join(', ')}.` }); return; }
    await run('save', () => api.saveReadings(p.id, changes, p.version), 'Revisión guardada.');
  }

  async function uploadFile(f: File) {
    if (!p) return;
    if (dirty && !window.confirm('Tienes cambios de revisión sin guardar. ¿Cargar el archivo de todas formas?')) return;
    await run('upload', () => api.uploadKm(p.id, f, p.version), `Archivo cargado: ${f.name}.`);
    if (fileRef.current) fileRef.current.value = '';
  }

  async function template() {
    if (!p) return;
    try { const f = await api.kmTemplate(p.id); download(f.name, f.blob, 'text/csv'); }
    catch (e) { setMsg({ kind: 'err', text: (e as Error).message }); }
  }

  async function breakdownFile() {
    if (!p) return;
    try { const f = await api.breakdownFile(p.id); download(f.name, f.blob, f.blob.type); }
    catch (e) { setMsg({ kind: 'err', text: (e as Error).message }); }
  }

  async function sendBreakdown() {
    if (!p) return;
    const to = (sendTo ?? p.breakdown.recipients.join(', ')).split(/[,;\s]+/).filter(Boolean);
    if (!to.length) { setMsg({ kind: 'err', text: 'Escribe al menos un correo del cliente.' }); return; }
    if (!window.confirm(`¿Enviar el desglose de ${periodLabel(p.period)} a ${to.join(', ')}?`)) return;
    await run('send', () => api.sendBreakdown(p.id, to, sendNote), `Desglose enviado a ${to.join(', ')}.`);
    setSendNote('');
  }

  function ask(text: string, required: boolean): string | null {
    const v = window.prompt(text);
    if (v === null) return null;
    if (required && !v.trim()) { setMsg({ kind: 'err', text: 'El comentario es obligatorio.' }); return null; }
    return v;
  }

  return (
    <Shell section="billing">
      <header className="lr-head">
        <div>
          <a className="lr-back" href={billingPath}>‹ Facturación</a>
          <div className="lr-head-l">
            <h1 className="lr-title">{p.client.name}</h1>
            <span className={PRELIQ_STATUS_CLASS[p.status]}>{p.statusLabel}</span>
          </div>
          <div className="lr-crumb">Preliquidación {periodLabel(p.period)}: {day(p.dates.from)} – {day(p.dates.to)} ({p.dates.days} días) · Km por {gps ? 'GPS integrado' : 'cargue manual'} · <a href={`${clientsPath}/${p.client.id}`}>Ver condiciones</a></div>
        </div>
      </header>
      <Message msg={msg} />

      {p.autoClose && p.editable && (
        <section className="lr-card lb-auto" aria-labelledby="cierre">
          <h2 className="lr-card-title" id="cierre">Cierre Automático</h2>
          <p className="lq-card-sub">Preparada por el sistema el {dateTime(p.autoClose.at)} al pasar el corte del cliente.</p>
          <ul className="lb-auto-list">
            {p.autoClose.notes.map(n => <li key={n} className="ok">{n}</li>)}
            {p.autoClose.todo.map(t => <li key={t} className="todo">{t}</li>)}
          </ul>
        </section>
      )}

      <div className="lb-split">
        <div className="lq-main">
          {p.editable && (
            <section className="lr-card" aria-labelledby="carga">
              <div className="lq-card-head"><h2 className="lr-card-title" id="carga">Carga De Kilómetros</h2><span className="lr-pill">{gps ? 'GPS' : 'Manual'}</span></div>
              <div className="lb-sources">
                {gps && (
                  <div className="lb-drop">
                    <b>GPS integrado</b>
                    <p className="lq-card-sub">Trae los km de cada vehículo entre el {day(p.dates.from)} y el {day(p.dates.to)}, con los días sin señal y el máximo diario.</p>
                    <div><button type="button" className="lr-btn lr-btn-solid" disabled={!!busy || !p.gpsAvailable}
                      onClick={() => run('gps', () => api.fetchGps(p.id, p.version), 'Km recibidos del GPS.')}>{busy === 'gps' ? 'Consultando…' : 'Traer Km Del GPS'}</button></div>
                    {!p.gpsAvailable && <p className="lq-note">La integración con la plataforma GPS no está configurada en este entorno. Carga el reporte que exporta la plataforma.</p>}
                  </div>
                )}
                <div className={`lb-drop ${drag ? 'drag' : ''}`}
                  onDragOver={e => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
                  onDrop={e => { e.preventDefault(); setDrag(false); const f = e.dataTransfer.files[0]; if (f) uploadFile(f); }}>
                  <b>{gps ? 'Reporte exportado del GPS' : 'Archivo de km del cliente'}</b>
                  <p className="lq-card-sub">Columnas: placa y km_recorridos, o odometro_inicial y odometro_final{gps ? '; opcionales dias_sin_senal y max_km_dia' : ''}. Archivo .csv o .xlsx; también puedes arrastrarlo aquí.</p>
                  <div className="lq-inline">
                    {!gps && <button type="button" className="lr-btn" onClick={template}>Descargar Plantilla</button>}
                    <button type="button" className={`lr-btn ${gps ? '' : 'lr-btn-solid'}`} disabled={!!busy} onClick={() => fileRef.current?.click()}>{busy === 'upload' ? 'Cargando…' : 'Cargar Archivo'}</button>
                    <input ref={fileRef} type="file" accept=".csv,.xlsx,.txt" hidden onChange={e => e.target.files?.[0] && uploadFile(e.target.files[0])} />
                  </div>
                  {!gps && <p className="lq-note">La plantilla trae las placas de la flota y el odómetro inicial tomado del cierre del mes anterior.</p>}
                </div>
              </div>
              {p.load.at && <p className="lq-note">Última carga: {p.load.origin} · {int(p.load.rows ?? 0)} placas · {dateTime(p.load.at)}{p.load.file && ` · ${p.load.file}`}{p.load.simulated && ' · datos simulados para pruebas'}</p>}
              {!!p.load.errors?.length && <p className="lq-msg err">Filas sin leer: {p.load.errors.slice(0, 8).join('; ')}{p.load.errors.length > 8 && ` y ${p.load.errors.length - 8} más`}.</p>}
              {!!p.load.duplicates?.length && <p className="lq-msg err">Placas repetidas en el archivo (quedó la última fila): {p.load.duplicates.join(', ')}.</p>}
            </section>
          )}

          <div className="lb-counts">
            <div className="lb-count crit"><b>{int(p.count.critical)}</b><span>Críticas</span></div>
            <div className="lb-count warn"><b>{int(p.count.warning)}</b><span>Advertencias</span></div>
            <div className="lb-count"><b>{int(p.count.ok)}</b><span>Sin novedad</span></div>
            <div className="lb-count crit"><b>{int(p.count.pending)}</b><span>Críticas sin revisar</span></div>
          </div>

          {rows.some(r => r.km != null && r.expectedKm) && (
            <section className="lr-card" aria-labelledby="disp">
              <div className="lq-card-head"><h2 className="lr-card-title" id="disp">Km Medidos Vs. Esperados</h2>
                {focus && <button type="button" className="lr-link" onClick={() => setFocus('')}>Ver todos</button>}</div>
              <Scatter rows={rows} deviation={p.client.deviationPct / 100} onPick={plate => { setFocus(plate); setFilter('all'); }} />
              <p className="lq-note">Cada punto es un vehículo. La banda es la desviación permitida (±{p.client.deviationPct}%) frente a su histórico, o frente al contrato si aún no hay histórico. Toca un punto para ver ese vehículo.</p>
            </section>
          )}

          {p.outside.length > 0 && (
            <p className="lq-msg err">{p.outside.length === 1 ? '1 placa llegó' : `${p.outside.length} placas llegaron`} en los datos pero no {p.outside.length === 1 ? 'está' : 'están'} en la flota del cliente y no se factura{p.outside.length === 1 ? '' : 'n'}: {p.outside.map(o => `${o.plate}${o.km != null ? ` (${int(o.km)} km)` : ''}`).join(', ')}. Si son del cliente, agrégalas en su ficha, pestaña Vehículos.</p>
          )}

          <section className="lr-card" aria-labelledby="veh">
            <div className="lq-card-head"><h2 className="lr-card-title" id="veh">Vehículos</h2>
              <input className="lr-field" type="search" placeholder="Buscar placa" aria-label="Buscar placa" value={q} onChange={e => { setQ(e.target.value); setFocus(''); }} /></div>
            <div className="lr-tabs" role="tablist" aria-label="Filtrar vehículos">
              {([['alerts', `Con alertas (${p.count.critical + p.count.warning})`], ['pending', `Pendientes (${p.count.pending})`], ['actions', `Con acción (${p.count.adjusted})`],
                ['ok', `Sin novedad (${p.count.ok})`], ['all', `Todos (${rows.length})`]] as [Filter, string][]).map(([k, label]) => (
                <button key={k} type="button" role="tab" className="lr-tab" aria-selected={filter === k && !focus} onClick={() => { setFilter(k); setFocus(''); }}>{label}</button>))}
            </div>
            <div className="lr-table-wrap">
              <table className="lr-table">
                <thead><tr><th>Placa</th><th className="lr-num">Llantas</th><th className="lr-num">Km</th><th className="lr-num">Km/día</th><th className="lr-num">Esperado</th>{!gps && <th>Odómetro</th>}<th>Alertas</th><th>Revisión</th></tr></thead>
                <tbody>{shown.length === 0 ? <tr><td colSpan={gps ? 7 : 8} className="lq-empty">{rows.length ? 'Ningún vehículo con este filtro.' : 'Sin vehículos en la flota.'}</td></tr>
                  : shown.map(r => {
                    const d = draftOf(r), changed = !!drafts[r.plate];
                    return (
                      <tr key={r.plate} className={focus === r.plate ? 'lb-focus' : r.pending ? 'lb-pending' : ''}>
                        <td className="lr-id">{r.plate}<div className="lq-help">{r.type}</div></td>
                        <td className="lr-num">{int(r.tires)}</td>
                        <td className="lr-num">{r.km == null ? '—' : int(r.km)}{r.billableKm !== (r.km ?? 0) && <div className="lq-help">factura {int(r.billableKm)}</div>}</td>
                        <td className="lr-num">{r.kmPerDay == null ? '—' : int(r.kmPerDay)}</td>
                        <td className="lr-num">{r.expectedKm ? int(r.expectedKm) : '—'}<div className="lq-help">{r.expectedSource}</div></td>
                        {!gps && <td>{r.reading?.odometerStart != null ? `${int(r.reading.odometerStart)} → ${int(r.reading.odometerEnd ?? 0)}` : '—'}</td>}
                        <td><div className="lb-flags">{r.flags.length ? r.flags.map(f => <span key={f.code} className={`lb-flag ${f.severity === 'crit' ? 'crit' : ''}`}>{f.message}</span>) : <span className="lb-flag ok">Sin novedad</span>}
                          {r.reading?.note && <span className="lq-help">{r.reading.note}</span>}</div></td>
                        <td><div className="lb-review">
                          <div className="lq-control"><select aria-label={`Acción para ${r.plate}`} disabled={!p.editable} value={d.action} onChange={e => setDraft(r, { action: e.target.value as ReadingAction })}>
                            {Object.entries(ACTIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></div>
                          {d.action === 'adjusted' && <div className="lq-control"><input type="number" min={0} aria-label={`Km ajustados de ${r.plate}`} placeholder="Km a facturar" disabled={!p.editable} value={d.adjustedKm} onChange={e => setDraft(r, { adjustedKm: e.target.value })} /><span className="u">km</span></div>}
                          {d.action !== 'measured' && <div className="lq-control"><input type="text" aria-label={`Motivo de ${r.plate}`} placeholder="Motivo (obligatorio)" disabled={!p.editable} value={d.reason} onChange={e => setDraft(r, { reason: e.target.value })} /></div>}
                          {changed && <span className="lq-help">Sin guardar</span>}
                        </div></td>
                      </tr>);
                  })}
                </tbody>
              </table>
            </div>
          </section>

          {dirty && (
            <div className="lb-sticky" role="region" aria-label="Cambios sin guardar">
              <span>{int(Object.keys(drafts).length)} vehículos con cambios sin guardar</span>
              <div className="lq-inline">
                <button type="button" className="lr-link" onClick={() => setDrafts({})}>Descartar</button>
                <button type="button" className="lr-btn lr-btn-solid" disabled={!!busy} onClick={saveReview}>{busy === 'save' ? 'Guardando…' : 'Guardar Revisión'}</button>
              </div>
            </div>
          )}
        </div>

        <aside className="lb-aside">
          <section className="lr-card" aria-labelledby="pre">
            <h2 className="lr-card-title" id="pre">Preliquidación</h2>
            <div className="lb-fleet">
              <div><span>Km promedio de la flota</span><b>{int(a.fleetAvgKm)} km/llanta</b>
                <small>{int(a.fleetTireKm)} km-llanta ÷ {int(a.fleetTires)} llantas (incluye vehículos sin recorrido)</small></div>
              <div><span>Fila</span><b>{a.tableRow != null ? int(a.tableRow) : '—'}</b></div>
            </div>
            {a.takeOrPay && <p className="lq-msg err">Take or pay: el promedio real ({int(a.fleetAvgKm)} km/llanta) no llegó al mínimo pactado de {int(a.takeOrPayKm ?? 0)} km/llanta. Se factura el mínimo: {int(a.fleetTires)} llantas × {int(a.takeOrPayKm ?? 0)} km con la tarifa de la fila {a.tableRow != null ? int(a.tableRow) : '—'}.</p>}
            <div className="lr-table-wrap">
              <table className="lr-table">
                <thead><tr><th>Línea</th><th className="lr-num">Subtotal</th></tr></thead>
                <tbody>{a.lines.length ? a.lines.map(x => (
                  <tr key={x.id}><td className="lq-wrap">{x.label}<div className="lq-help">{int(x.tireKm)} km-llanta × {x.rate != null ? dec2(+x.rate) : '—'} · {int(x.tires)} llantas{a.takeOrPay && x.measuredTireKm != null && ` · recorrió ${int(x.measuredTireKm)}`}</div></td>
                    <td className="lr-num">{money(x.subtotal)}</td></tr>))
                  : <tr><td colSpan={2} className="lq-empty">Sin km facturables.</td></tr>}</tbody>
              </table>
            </div>
            <div className="lb-inv-head"><b>{money(a.total)}</b><span>Total con IVA · {int(a.billedVehicles)} de {int(a.vehicles)} vehículos facturados</span></div>
            <InvoiceLines a={a} scheme={p.client.scheme} vatRate={p.client.vatRate} withholdingPct={p.client.withholdingPct}
              icaPerMille={p.client.icaPerMille} vatWithholdingPct={p.client.vatWithholdingPct} softwareShare={a.softwareShare} />
            <div className="lb-dates"><div>Emisión<b>{day(p.dates.issue)}</b></div><div>Vence<b>{day(p.dates.due)}</b></div><div>Km<b>{KM_SOURCES[p.source === 'gps' ? 'gps' : 'manual']}</b></div></div>
            {p.frozen && <p className="lq-note">Valores congelados al aprobar{p.approvedAt && ` el ${dateTime(p.approvedAt)}`}.</p>}
          </section>

          <section className="lr-card" aria-labelledby="wf">
            <h2 className="lr-card-title" id="wf">Aprobación</h2>
            {p.status === 'approved' ? <p className="lq-msg ok">Aprobada por {p.approvedBy} el {dateTime(p.approvedAt)}. Lista para emitir la factura electrónica.</p>
              : <Checklist checks={p.checks} />}
            {p.status === 'review' && <p className="lq-note">Enviada por {p.submittedBy} el {dateTime(p.submittedAt)}.{!p.canApprove && ' Espera la aprobación de Finanzas.'}</p>}
            <div className="lq-actions">
              {p.editable && <button type="button" className="lr-btn lr-btn-solid" disabled={!!busy || dirty || p.checks.some(c => !c.ok)}
                onClick={() => run('submit', () => api.submit(p.id, p.version), 'Enviada a aprobación.')}>Enviar A Aprobación</button>}
              {p.status === 'review' && p.canApprove && <>
                <button type="button" className="lr-btn lr-btn-solid" disabled={!!busy} onClick={() => run('approve', () => api.approve(p.id, p.version), 'Preliquidación aprobada.')}>Aprobar</button>
                <button type="button" className="lr-btn" disabled={!!busy} onClick={() => { const c = ask('¿Qué hay que corregir?', true); if (c) run('return', () => api.returnToDraft(p.id, c, p.version), 'Devuelta para corrección.'); }}>Devolver</button>
              </>}
              {p.status === 'approved' && p.canApprove && <button type="button" className="lr-btn" disabled={!!busy}
                onClick={() => { const c = ask('Motivo para reabrir (la factura aún no debe estar emitida):', true); if (c) run('reopen', () => api.reopen(p.id, c, p.version), 'Preliquidación reabierta.'); }}>Reabrir</button>}
            </div>
            {dirty && p.editable && <p className="lq-note">Guarda la revisión antes de enviar.</p>}
          </section>

          <section className="lr-card" aria-labelledby="desglose">
            <h2 className="lr-card-title" id="desglose">Desglose Para El Cliente</h2>
            <p className="lq-card-sub">Excel con los km de cada vehículo, sus neumáticos, la tarifa de la fila aplicada y el total de la factura, con las fórmulas a la vista.</p>
            <div className="lq-actions">
              <button type="button" className="lr-btn" onClick={breakdownFile}>{p.status === 'approved' ? 'Descargar Excel' : 'Descargar Borrador'}</button>
            </div>
            {p.status === 'approved' ? <>
              <label className="lq-stack"><span className="lq-label">Para</span>
                <div className="lq-control"><input type="text" aria-label="Correos del cliente" placeholder="correo@cliente.co"
                  value={sendTo ?? p.breakdown.recipients.join(', ')} onChange={e => setSendTo(e.target.value)} /></div>
                <small className="lq-help">Contactos de facturación y cartera del cliente. Separa varios correos con coma.</small></label>
              <label className="lq-stack"><span className="lq-label">Mensaje (opcional)</span>
                <div className="lq-control"><textarea rows={2} value={sendNote} onChange={e => setSendNote(e.target.value)} /></div></label>
              <div className="lq-actions">
                <button type="button" className="lr-btn lr-btn-solid" disabled={!!busy} onClick={sendBreakdown}>{busy === 'send' ? 'Enviando…' : 'Enviar Al Cliente'}</button>
              </div>
              {p.breakdown.lastSent && <p className="lq-note">Último envío: {dateTime(p.breakdown.lastSent.at)}{p.breakdown.lastSent.user && ` por ${p.breakdown.lastSent.user}`} a {p.breakdown.lastSent.to.join(', ')}.</p>}
            </> : <p className="lq-note">Se envía al cliente cuando la preliquidación esté aprobada. El borrador es para revisarlo antes.</p>}
          </section>

          <section className="lr-card" aria-labelledby="hist">
            <h2 className="lr-card-title" id="hist">Historial</h2>
            <ul className="lb-history">{p.history.map(h => <li key={h.id}><time>{dateTime(h.at)}{h.user && ` · ${h.user}`}</time>{h.message}</li>)}</ul>
          </section>
        </aside>
      </div>
    </Shell>
  );
}

function Scatter({ rows, deviation, onPick }: { rows: PreliqRow[]; deviation: number; onPick: (plate: string) => void }) {
  const pts = rows.filter(r => r.km != null && r.km >= 0 && r.expectedKm);
  const W = 640, H = 300, L = 56, B = 34, T = 12, R = 12;
  const max = Math.max(1, ...pts.map(r => Math.max(r.expectedKm ?? 0, r.km ?? 0))) * 1.06;
  const X = (v: number) => L + (v / max) * (W - L - R), Y = (v: number) => H - B - (v / max) * (H - B - T);
  const ticks = [0, 0.25, 0.5, 0.75, 1].map(f => Math.round((max * f) / 500) * 500);
  return (
    <svg className="lr-chart lb-scatter" viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="Km medidos frente a esperados por vehículo">
      {ticks.map(t => <g key={t}><line x1={L} x2={W - R} y1={Y(t)} y2={Y(t)} stroke="var(--line)" /><text x={L - 6} y={Y(t) + 3} textAnchor="end">{int(t)}</text>
        <text x={X(t)} y={H - B + 16} textAnchor="middle">{int(t)}</text></g>)}
      <polygon points={`${X(0)},${Y(0)} ${X(max)},${Y(max * (1 + deviation))} ${X(max)},${Y(max * (1 - deviation))}`} fill="var(--teal-100)" />
      <line x1={X(0)} y1={Y(0)} x2={X(max)} y2={Y(max)} stroke="var(--teal-500)" strokeDasharray="4 4" />
      <text x={(L + W - R) / 2} y={H - 4} textAnchor="middle">Km esperados</text>
      <text x={12} y={(T + H - B) / 2} textAnchor="middle" transform={`rotate(-90 12 ${(T + H - B) / 2})`}>Km medidos</text>
      {pts.map(r => {
        const color = r.critical ? 'var(--orange-700)' : r.warning ? 'var(--orange-500)' : 'var(--teal-600)';
        return <circle key={r.plate} cx={X(r.expectedKm ?? 0)} cy={Y(r.km ?? 0)} r={r.critical || r.warning ? 5.5 : 4} fill={color}
          fillOpacity={r.critical || r.warning ? 1 : 0.55} stroke="var(--surface-card)" strokeWidth={1} tabIndex={0} role="button"
          aria-label={`${r.plate}: ${int(r.km ?? 0)} km medidos, ${int(r.expectedKm ?? 0)} esperados`}
          onClick={() => onPick(r.plate)} onKeyDown={e => { if (e.key === 'Enter') onPick(r.plate); }}>
          <title>{`${r.plate}: ${int(r.km ?? 0)} km medidos, ${int(r.expectedKm ?? 0)} esperados`}</title></circle>;
      })}
    </svg>
  );
}
