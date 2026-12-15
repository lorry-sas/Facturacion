'use client';
// Pieces shared by the billing screens.
import type { ReactNode } from 'react';
import { useBilling } from '../api';
import { fontClasses } from '../../quoting/fonts';
import { dec2, money } from '../../quoting/format';
import type { Amounts, Check } from '../types';
import '../../quoting/styles/lorry.css';
import '../../quoting/styles/quoting.css';
import '../styles/billing.css';

export function Shell({ section, children }: { section: 'clients' | 'billing'; children: ReactNode }) {
  const { clientsPath, billingPath } = useBilling();
  return (
    <div className={`lorry-ui ${fontClasses}`}>
      <div className="lq-page">
        <nav className="lb-nav" aria-label="Módulo de clientes">
          <a href={clientsPath} aria-current={section === 'clients' ? 'page' : undefined}>Clientes</a>
          <a href={billingPath} aria-current={section === 'billing' ? 'page' : undefined}>Facturación</a>
        </nav>
        {children}
      </div>
    </div>
  );
}

export function Ring({ value }: { value: number }) {
  const r = 22, c = 2 * Math.PI * r, done = value >= 1;
  return (
    <svg className="lr-ring" viewBox="0 0 52 52" aria-hidden="true">
      <circle cx="26" cy="26" r={r} fill="none" stroke="var(--track)" strokeWidth="5" />
      <circle cx="26" cy="26" r={r} fill="none" stroke={done ? 'var(--success)' : 'var(--orange-500)'} strokeWidth="5"
        strokeDasharray={`${c * value} ${c}`} transform="rotate(-90 26 26)" strokeLinecap="round" />
      <text x="26" y="30" textAnchor="middle">{Math.round(value * 100)}%</text>
    </svg>
  );
}

export function Checklist({ checks, warnings = [] }: { checks: Check[]; warnings?: { label: string; hint: string }[] }) {
  return (
    <ul className="lb-checks">
      {checks.map(c => (
        <li key={c.label} className={c.ok ? 'ok' : 'no'}>
          <i aria-hidden="true">{c.ok ? '✓' : ''}</i>
          <span>{c.label}{!c.ok && <small>{c.hint}</small>}<span className="lq-sr">{c.ok ? ' (cumple)' : ' (pendiente)'}</span></span>
        </li>
      ))}
      {warnings.map(w => (
        <li key={w.label} className="warn"><i aria-hidden="true">!</i><span>{w.label}<small>{w.hint}</small></span></li>
      ))}
    </ul>
  );
}

export function InvoiceLines({ a, scheme, vatRate, withholdingPct, icaPerMille, vatWithholdingPct, softwareShare }: {
  a: Amounts; scheme: string; vatRate: number; withholdingPct: number; icaPerMille: number; vatWithholdingPct: number; softwareShare: number;
}) {
  const pref = scheme === 'preferential';
  const sw = Math.round(softwareShare * 100);
  return (
    <dl className="lb-inv">
      <dt>{pref ? `CPK (${100 - sw}%)` : 'CPK'}</dt><dd>{money(a.cpk)}</dd>
      {pref && <><dt>Software sin IVA ({sw}%)</dt><dd>{money(a.software)}</dd></>}
      <dt>IVA {dec2(vatRate).replace(',00', '')}% sobre CPK</dt><dd>{money(a.vat)}</dd>
      <dt className="t">Total factura</dt><dd className="t">{money(a.total)}</dd>
      <dt>Retención en la fuente {dec2(withholdingPct).replace(',00', '')}%</dt><dd>− {money(a.withholding)}</dd>
      <dt>ReteICA {String(icaPerMille).replace('.', ',')}‰</dt><dd>− {money(a.ica)}</dd>
      {vatWithholdingPct > 0 && <><dt>ReteIVA {dec2(vatWithholdingPct).replace(',00', '')}%</dt><dd>− {money(a.vatWithholding)}</dd></>}
      <dt className="t">Neto a recibir</dt><dd className="t">{money(a.net)}</dd>
    </dl>
  );
}

export function Message({ msg }: { msg: { kind: 'ok' | 'err'; text: string } | null }) {
  if (!msg) return null;
  return <p className={`lq-msg ${msg.kind}`} role={msg.kind === 'err' ? 'alert' : 'status'}>{msg.text}</p>;
}
