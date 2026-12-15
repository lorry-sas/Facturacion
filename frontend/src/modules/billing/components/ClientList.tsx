'use client';
// Clients and the state of their commercial conditions.
import { useEffect, useState } from 'react';
import { useBilling } from '../api';
import { dateTime, int, millions } from '../../quoting/format';
import { CLIENT_STATUS, CLIENT_STATUS_CLASS, KM_SOURCE_SHORT, SCHEMES } from '../labels';
import type { AcceptedQuote, ClientSummary } from '../types';
import { Message, Shell } from './common';

export default function ClientList() {
  const { api, clientsPath } = useBilling();
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('');
  const [rows, setRows] = useState<ClientSummary[] | null>(null);
  const [quotes, setQuotes] = useState<AcceptedQuote[]>([]);
  const [msg, setMsg] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);
  const [busy, setBusy] = useState<number | null>(null);

  useEffect(() => {
    const t = setTimeout(() => { api.clients(q, status).then(setRows).catch(e => setMsg({ kind: 'err', text: e.message })); }, 200);
    return () => clearTimeout(t);
  }, [api, q, status]);
  useEffect(() => { api.acceptedQuotes().then(setQuotes).catch(() => {}); }, [api]);

  async function fromQuote(id: number) {
    setBusy(id);
    try {
      const c = await api.createFromQuote(id);
      window.location.href = `${clientsPath}/${c.id}`;
    } catch (e) { setMsg({ kind: 'err', text: (e as Error).message }); setBusy(null); }
  }

  const all = rows ?? [];
  const active = all.filter(c => c.status === 'active');
  const ready = all.filter(c => c.status !== 'active' && c.status !== 'terminated' && c.readiness.ready);
  const preparing = all.filter(c => (c.status === 'draft' || c.status === 'review') && !c.readiness.ready);

  return (
    <Shell section="clients">
      <header className="lr-head">
        <div>
          <h1 className="lr-title">Clientes</h1>
          <div className="lr-crumb">Condiciones comerciales para iniciar la facturación</div>
        </div>
        <div className="lq-head-actions"><a className="lr-btn lr-btn-solid" href={`${clientsPath}/new`}>Nuevo Cliente</a></div>
      </header>

      <div className="lq-kpis">
        <div className="lq-kpi"><span className="lr-kpi-label">Facturando</span><span className="lr-kpi-value">{int(active.length)}</span><span>clientes activos</span></div>
        <div className="lq-kpi"><span className="lr-kpi-label">Listos para iniciar</span><span className="lr-kpi-value">{int(ready.length)}</span><span>condiciones completas</span></div>
        <div className="lq-kpi"><span className="lr-kpi-label">En preparación</span><span className="lr-kpi-value">{int(preparing.length)}</span><span>con puntos pendientes</span></div>
        <div className="lq-kpi"><span className="lr-kpi-label">Factura mensual estimada</span><span className="lr-kpi-value">{millions(active.reduce((s, c) => s + c.estimatedTotal, 0))}</span><span>clientes activos, con IVA</span></div>
      </div>

      {quotes.length > 0 && (
        <section className="lr-card" aria-labelledby="fq">
          <div className="lq-card-head"><h2 className="lr-card-title" id="fq">Ofertas Aceptadas Sin Cliente</h2></div>
          <p className="lq-card-sub">Crea el cliente con la tabla de tarifas y las condiciones que el cliente aceptó. Luego completa contactos, fecha de inicio y la flota por vehículo.</p>
          <div className="lr-table-wrap">
            <table className="lr-table">
              <thead><tr><th>Cliente</th><th>Oferta</th><th>Aceptada</th><th>Contrato</th><th></th></tr></thead>
              <tbody>{quotes.map(x => (
                <tr key={x.id}>
                  <td className="lr-id">{x.clientName}<div className="lq-help">NIT {x.taxId}</div></td>
                  <td><span className="lr-pill lr-pill-code">{x.number}</span></td>
                  <td>{dateTime(x.acceptedAt)}</td>
                  <td>{x.contractApproved ? <span className="lr-status">Aprobado</span> : <span className="lr-status lr-status-off">En preparación</span>}</td>
                  <td className="lr-num"><button type="button" className="lr-btn" disabled={busy !== null} onClick={() => fromQuote(x.id)}>{busy === x.id ? 'Creando…' : 'Crear Cliente'}</button></td>
                </tr>))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <div className="lr-filters" role="search">
        <input className="lr-field lq-grow" type="search" placeholder="Razón social, NIT o ciudad" aria-label="Buscar cliente" value={q} onChange={e => setQ(e.target.value)} />
        <select className="lr-field" aria-label="Filtrar por estado" value={status} onChange={e => setStatus(e.target.value)}>
          <option value="">Todos los estados</option>
          {Object.entries(CLIENT_STATUS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <button type="button" className="lr-link" onClick={() => { setQ(''); setStatus(''); }}>Limpiar Filtros</button>
      </div>
      <Message msg={msg} />

      <div className="lr-table-wrap">
        <table className="lr-table">
          <thead><tr><th>Cliente</th><th>Ciudad</th><th>Esquema</th><th>Km</th><th className="lr-num">Llantas</th><th className="lr-num">Km prom. flota</th><th className="lr-num">Factura mes est.</th><th>Preparación</th><th>Estado</th></tr></thead>
          <tbody>
            {rows === null ? <tr><td colSpan={9} className="lq-empty">Cargando…</td></tr>
              : rows.length === 0 ? <tr><td colSpan={9} className="lq-empty">No hay clientes para mostrar</td></tr>
              : rows.map(c => (
                <tr key={c.id}>
                  <td className="lr-id"><a href={`${clientsPath}/${c.id}`}>{c.name}</a><div className="lq-help">NIT {c.taxId}{c.quoteNumber && ` · ${c.quoteNumber}`}</div></td>
                  <td>{c.city || '—'}</td>
                  <td><span className="lr-pill">{SCHEMES[c.scheme]}</span></td>
                  <td>{KM_SOURCE_SHORT[c.kmSource]}</td>
                  <td className="lr-num">{c.tires ? int(c.tires) : '—'}</td>
                  <td className="lr-num">{c.fleetAvgKm ? int(c.fleetAvgKm) : '—'}</td>
                  <td className="lr-num">{c.estimatedTotal ? millions(c.estimatedTotal) : '—'}</td>
                  <td>{c.readiness.ok}/{c.readiness.total}{c.readiness.ready && ' ✓'}</td>
                  <td><span className={CLIENT_STATUS_CLASS[c.status]}>{CLIENT_STATUS[c.status]}</span></td>
                </tr>
              ))}
          </tbody>
        </table>
      </div>
    </Shell>
  );
}
