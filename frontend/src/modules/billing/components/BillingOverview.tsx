'use client';
// Month view: every client that bills, the state of its preliquidation and the amount to invoice.
import { useEffect, useState } from 'react';
import { useBilling } from '../api';
import { int, millions } from '../../quoting/format';
import { CLIENT_STATUS, KM_SOURCE_SHORT, PRELIQ_STATUS, PRELIQ_STATUS_CLASS, currentPeriod, periodLabel, shiftPeriod } from '../labels';
import type { OverviewRow } from '../types';
import { Message, Shell } from './common';

export default function BillingOverview() {
  const { api, billingPath, clientsPath } = useBilling();
  const [period, setPeriod] = useState(() => shiftPeriod(currentPeriod(), -1));
  const [rows, setRows] = useState<OverviewRow[] | null>(null);
  const [filter, setFilter] = useState('');
  const [msg, setMsg] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);
  const [busy, setBusy] = useState<number | null>(null);

  useEffect(() => {
    setRows(null);
    api.overview(period).then(r => setRows(r.rows)).catch(e => setMsg({ kind: 'err', text: e.message }));
  }, [api, period]);

  async function open(clientId: number) {
    setBusy(clientId);
    try {
      const r = await api.openPreliquidation(clientId, period);
      window.location.href = `${billingPath}/${r.id}`;
    } catch (e) { setMsg({ kind: 'err', text: (e as Error).message }); setBusy(null); }
  }

  const all = rows ?? [];
  const billing = all.filter(r => r.client.status === 'active' || r.preliquidation);
  const approved = billing.filter(r => r.preliquidation?.status === 'approved');
  const inReview = billing.filter(r => r.preliquidation?.status === 'review');
  const alerts = billing.reduce((s, r) => s + (r.counts?.pending ?? 0), 0);
  const shown = all.filter(r => !filter || (filter === 'none' ? !r.preliquidation : r.preliquidation?.status === filter));
  const periods = Array.from({ length: 13 }, (_, i) => shiftPeriod(currentPeriod(), -i));

  return (
    <Shell section="billing">
      <header className="lr-head">
        <div>
          <h1 className="lr-title">Facturación</h1>
          <div className="lr-crumb">Preliquidación mensual por cliente: km, validación y aprobación antes de la factura electrónica</div>
        </div>
        <div className="lq-head-actions">
          <select className="lr-select" aria-label="Periodo" value={period} onChange={e => setPeriod(e.target.value)}>
            {periods.map(p => <option key={p} value={p}>{periodLabel(p)}</option>)}
          </select>
        </div>
      </header>

      <div className="lq-kpis">
        <div className="lq-kpi"><span className="lr-kpi-label">Clientes a facturar</span><span className="lr-kpi-value">{int(billing.length)}</span><span>{periodLabel(period)}</span></div>
        <div className="lq-kpi"><span className="lr-kpi-label">Aprobadas</span><span className="lr-kpi-value">{int(approved.length)}</span><span>{millions(approved.reduce((s, r) => s + (r.total ?? 0), 0))} con IVA</span></div>
        <div className="lq-kpi"><span className="lr-kpi-label">En aprobación</span><span className="lr-kpi-value">{int(inReview.length)}</span><span>esperan a Finanzas</span></div>
        <div className="lq-kpi"><span className="lr-kpi-label">Alertas críticas</span><span className="lr-kpi-value">{int(alerts)}</span><span>vehículos por revisar</span></div>
      </div>

      <div className="lr-filters">
        <select className="lr-field" aria-label="Filtrar por estado" value={filter} onChange={e => setFilter(e.target.value)}>
          <option value="">Todos los estados</option><option value="none">Sin iniciar</option>
          {Object.entries(PRELIQ_STATUS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </div>
      <Message msg={msg} />

      <div className="lr-table-wrap">
        <table className="lr-table">
          <thead><tr><th>Cliente</th><th>Km</th><th className="lr-num">Vehículos</th><th className="lr-num">Alertas</th><th className="lr-num">Total con IVA</th><th>Preliquidación</th><th></th></tr></thead>
          <tbody>
            {rows === null ? <tr><td colSpan={7} className="lq-empty">Cargando…</td></tr>
              : shown.length === 0 ? <tr><td colSpan={7} className="lq-empty">No hay clientes para mostrar</td></tr>
              : shown.map(r => (
                <tr key={r.client.id}>
                  <td className="lr-id"><a href={`${clientsPath}/${r.client.id}`}>{r.client.name}</a>
                    <div className="lq-help">NIT {r.client.taxId}{r.client.status !== 'active' && ` · ${CLIENT_STATUS[r.client.status]}`}</div></td>
                  <td>{KM_SOURCE_SHORT[r.client.kmSource]}</td>
                  <td className="lr-num">{int(r.client.vehicles)}</td>
                  <td className="lr-num">{r.counts ? (r.counts.pending ? <span className="lb-flag crit">{r.counts.pending} críticas</span> : r.counts.warning ? <span className="lb-flag">{r.counts.warning} advertencias</span> : '0') : '—'}</td>
                  <td className="lr-num">{r.total != null ? millions(r.total) : '—'}</td>
                  <td>{r.preliquidation ? <span className={PRELIQ_STATUS_CLASS[r.preliquidation.status]}>{PRELIQ_STATUS[r.preliquidation.status]}</span> : <span className="lr-status lr-status-off">Sin iniciar</span>}</td>
                  <td className="lr-num">
                    {r.preliquidation ? <a className="lr-btn" href={`${billingPath}/${r.preliquidation.id}`}>Abrir</a>
                      : r.canOpen ? <button type="button" className="lr-btn" disabled={busy !== null} onClick={() => open(r.client.id)}>{busy === r.client.id ? 'Abriendo…' : 'Iniciar Preliquidación'}</button>
                      : <span className="lq-help">{r.client.status === 'active' ? 'Antes del inicio' : 'No factura aún'}</span>}
                  </td>
                </tr>
              ))}
          </tbody>
        </table>
      </div>
    </Shell>
  );
}
