'use client';
// Fleet in the service: tires of each tariff line per vehicle (turns each vehicle's km into tire-km).
import { useEffect, useMemo, useRef, useState } from 'react';
import { useBilling } from '../api';
import { dateTime, download, int } from '../../quoting/format';
import type { ClientDetail, LccFleet, Vehicle } from '../types';
import { Message } from './common';

const PAGE = 50;

export default function VehicleEditor({ client, blocked, onSaved }: { client: ClientDetail; blocked: string; onSaved: () => void }) {
  const { api } = useBilling();
  const [rows, setRows] = useState<Vehicle[] | null>(null);
  const [version, setVersion] = useState(client.version);
  const [dirty, setDirty] = useState(false);
  const [q, setQ] = useState('');
  const [page, setPage] = useState(0);
  const [msg, setMsg] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [source, setSource] = useState<'manual' | 'file' | 'lcc'>('manual');
  const [preview, setPreview] = useState<LccFleet | null>(null);
  const lcc = client.fleetProvider;
  const fileRef = useRef<HTMLInputElement>(null);
  const lines = client.lines.filter(l => l.id != null);

  useEffect(() => {
    api.vehicles(client.id).then(r => { setRows(r.vehicles); setVersion(r.version); setDirty(false); })
      .catch(e => setMsg({ kind: 'err', text: e.message }));
  }, [api, client.id]);

  const touched = () => { setDirty(true); setSource('manual'); };
  const edit = (plate: string, patch: Partial<Vehicle>) => {
    setRows(rs => (rs ?? []).map(v => (v.plate === plate ? { ...v, ...patch } : v))); touched();
  };
  const totals = useMemo(() => {
    const t: Record<string, number> = {};
    (rows ?? []).forEach(v => Object.entries(v.tires).forEach(([k, n]) => { t[k] = (t[k] ?? 0) + (+n || 0); }));
    return t;
  }, [rows]);
  const shown = (rows ?? []).filter(v => !q || v.plate.includes(q.toUpperCase()) || v.type.toLowerCase().includes(q.toLowerCase()));
  const pages = Math.max(1, Math.ceil(shown.length / PAGE));

  function add() {
    const plate = (window.prompt('Placa del vehículo:') ?? '').toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 10);
    if (!plate) return;
    if ((rows ?? []).some(v => v.plate === plate)) { setMsg({ kind: 'err', text: `La placa ${plate} ya está en la flota.` }); return; }
    setRows(rs => [{ plate, type: '', tires: {} }, ...(rs ?? [])]); touched(); setQ(''); setPage(0);
  }

  async function readFile(f: File) {
    setBusy(true); setMsg(null);
    try {
      const r = await api.readFleetFile(client.id, f);
      setRows(r.vehicles); setDirty(true); setPage(0); setSource('file'); setPreview(null);
      setMsg({ kind: 'ok', text: `Leí ${int(r.vehicles.length)} vehículos del archivo. Revisa y guarda para reemplazar la flota.` });
    } catch (e) { setMsg({ kind: 'err', text: (e as Error).message }); }
    finally { setBusy(false); if (fileRef.current) fileRef.current.value = ''; }
  }

  async function fromLcc() {
    setBusy(true); setMsg(null);
    try {
      const r = await api.fleetFromLcc(client.id);
      setRows(r.vehicles); setDirty(true); setPage(0); setQ(''); setSource('lcc'); setPreview(r);
      const n = r.added.length + r.removed.length + r.changed.length;
      setMsg({ kind: 'ok', text: n ? `${r.provider}: ${int(r.vehicles.length)} vehículos. Revisa los cambios y guarda para actualizar la flota.`
        : `${r.provider}: ${int(r.vehicles.length)} vehículos, sin cambios frente a la flota actual.` });
    } catch (e) { setMsg({ kind: 'err', text: (e as Error).message }); }
    finally { setBusy(false); }
  }

  async function save() {
    if (!rows) return;
    setBusy(true); setMsg(null);
    try {
      const r = await api.saveVehicles(client.id, rows, version, source);
      setVersion(r.version); setDirty(false); setPreview(null);
      setMsg({ kind: 'ok', text: `Flota guardada: ${int(r.vehicles)} vehículos${r.removed ? `, ${int(r.removed)} retirados` : ''}.` });
      onSaved();
    } catch (e) { setMsg({ kind: 'err', text: (e as Error).message }); }
    finally { setBusy(false); }
  }

  async function template() {
    try { const f = await api.fleetTemplate(client.id); download(f.name, f.blob, 'text/csv'); }
    catch (e) { setMsg({ kind: 'err', text: (e as Error).message }); }
  }

  if (!lines.length) return <section className="lr-card"><h2 className="lr-card-title">Vehículos</h2><p className="lq-card-sub">Primero registra y guarda las líneas en Tarifas Y Flota.</p></section>;

  return (
    <section className="lr-card">
      <div className="lq-card-head">
        <h2 className="lr-card-title">Vehículos (Anexo De Flota)</h2>
        <div className="lq-inline">
          {lcc.available && <button type="button" className="lr-btn lr-btn-solid" disabled={!!blocked || busy} onClick={fromLcc}>{busy ? 'Consultando…' : 'Traer De Lorry Control Center'}</button>}
          <button type="button" className="lr-btn" onClick={template}>Descargar Plantilla</button>
          <button type="button" className="lr-btn" disabled={!!blocked || busy} onClick={() => fileRef.current?.click()}>Cargar Flota</button>
          <input ref={fileRef} type="file" accept=".csv,.xlsx" hidden onChange={e => e.target.files?.[0] && readFile(e.target.files[0])} />
          <button type="button" className="lr-btn" disabled={!!blocked} onClick={add}>Agregar Vehículo</button>
          <button type="button" className={`lr-btn ${lcc.available ? '' : 'lr-btn-solid'}`} disabled={!!blocked || busy || !dirty} onClick={save}>{busy ? 'Guardando…' : dirty ? 'Guardar Flota' : 'Flota Guardada'}</button>
        </div>
      </div>
      <p className="lq-card-sub">Cuántas llantas de cada línea lleva cada vehículo. Con esto, los km de cada vehículo se convierten en km-llanta y se calcula el promedio de la flota.</p>
      <p className="lq-note">{lcc.available
        ? `La flota se trae de ${lcc.name}: vehículos en servicio y llantas montadas, asignadas a cada línea por medida y tipo. ${client.fleetSyncedAt ? `Última actualización: ${dateTime(client.fleetSyncedAt)}.` : 'Aún no se ha traído.'}`
        : 'La integración con Lorry Control Center no está configurada en este entorno: registra la flota con el archivo o a mano.'}</p>
      {blocked && <p className="lq-msg err">{blocked}</p>}
      <Message msg={msg} />
      {preview && dirty && (
        <div className="lb-sync">
          <b>Cambios frente a la flota guardada</b>
          <ul>
            <li>{preview.added.length ? `Nuevos (${preview.added.length}): ${preview.added.join(', ')}` : 'Sin vehículos nuevos'}</li>
            <li>{preview.removed.length ? `Salen de la flota (${preview.removed.length}): ${preview.removed.join(', ')}` : 'Ningún vehículo sale'}</li>
            <li>{preview.changed.length ? `Con cambios de tipo o llantas (${preview.changed.length}): ${preview.changed.join(', ')}` : 'Sin cambios de llantas'}</li>
          </ul>
          {preview.unmatched.length > 0 && <p className="lq-msg err">Llantas sin línea de tarifa, que no se facturan: {preview.unmatched.map(u => `${u.plate} ${u.count} × ${u.size || 'sin medida'}${u.kind ? ` ${u.kind === 'retread' ? 'reencauche' : 'original'}` : ''}`).join('; ')}. Corrígelas en Lorry Control Center o agrega la línea en Tarifas Y Flota.</p>}
          {preview.duplicates.length > 0 && <p className="lq-msg err">Placas repetidas en Lorry Control Center (quedó la última): {preview.duplicates.join(', ')}.</p>}
        </div>
      )}
      <p className="lq-note">{int((rows ?? []).length)} vehículos · {lines.map(l => `${l.label}: ${int(totals[String(l.id)] ?? 0)} de ${int(l.tires)} llantas`).join(' · ')}</p>
      <input className="lr-field" type="search" placeholder="Buscar placa o tipo" aria-label="Buscar vehículo" value={q} onChange={e => { setQ(e.target.value); setPage(0); }} />
      <div className="lr-table-wrap">
        <table className="lr-table">
          <thead><tr><th>Placa</th><th>Tipo</th>{lines.map(l => <th key={l.id} className="lr-num">{l.label}</th>)}<th></th></tr></thead>
          <tbody>{rows === null ? <tr><td colSpan={lines.length + 3} className="lq-empty">Cargando…</td></tr>
            : shown.length === 0 ? <tr><td colSpan={lines.length + 3} className="lq-empty">Sin vehículos.</td></tr>
            : shown.slice(page * PAGE, page * PAGE + PAGE).map(v => (
              <tr key={v.plate}>
                <td className="lr-id">{v.plate}{preview && dirty && (preview.added.includes(v.plate) ? <div className="lq-help">Nuevo</div> : preview.changed.includes(v.plate) ? <div className="lq-help">Cambió</div> : null)}</td>
                <td><div className="lq-control"><input type="text" aria-label={`Tipo de ${v.plate}`} value={v.type} disabled={!!blocked} onChange={e => edit(v.plate, { type: e.target.value })} /></div></td>
                {lines.map(l => (
                  <td key={l.id}><div className="lq-control"><input type="number" min={0} max={60} aria-label={`${l.label} en ${v.plate}`} disabled={!!blocked}
                    value={v.tires[String(l.id)] ?? ''} onChange={e => edit(v.plate, { tires: { ...v.tires, [String(l.id)]: +e.target.value || 0 } })} /></div></td>
                ))}
                <td><button type="button" className="lr-link" disabled={!!blocked} onClick={() => { setRows(rs => (rs ?? []).filter(x => x.plate !== v.plate)); touched(); }}>Retirar</button></td>
              </tr>))}
          </tbody>
        </table>
      </div>
      {pages > 1 && (
        <div className="lr-pager"><span>Página {page + 1} de {pages}</span>
          <div className="lr-pages">{Array.from({ length: pages }, (_, i) => (
            <button key={i} type="button" className="lr-page" aria-current={i === page ? 'page' : undefined} onClick={() => setPage(i)}>{i + 1}</button>))}</div></div>
      )}
    </section>
  );
}
