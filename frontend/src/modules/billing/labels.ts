// User-facing labels (Spanish) shared by the billing screens.
import type { ClientStatus, Cutoff, KmSource, PreliquidationStatus, ReadingAction, Scheme } from './types';

export const CLIENT_STATUS: Record<ClientStatus, string> = {
  draft: 'Borrador', review: 'En revisión', active: 'Facturando', suspended: 'Suspendido', terminated: 'Terminado',
};
export const CLIENT_STATUS_CLASS: Record<ClientStatus, string> = {
  draft: 'lr-status lr-status-off', review: 'lr-status lr-status-warn', active: 'lr-status',
  suspended: 'lr-status lr-status-warn', terminated: 'lr-status lr-status-off',
};
export const SCHEMES: Record<Scheme, string> = { standard: 'Estándar', preferential: 'Preferencial' };
export const KM_SOURCES: Record<KmSource, string> = { gps: 'GPS integrado', manual: 'Reporte del cliente', inspection: 'Inspección de Lorry' };
export const KM_SOURCE_SHORT: Record<KmSource, string> = { gps: 'GPS', manual: 'Manual', inspection: 'Inspección' };
export const CUTOFFS: Record<Cutoff, string> = { end: 'Fin de mes', '25': 'Día 25', '20': 'Día 20', '15': 'Día 15' };
export const KINDS: Record<string, string> = { original: 'Original', retread: 'Reencauche', '': 'Todas' };
export const PRELIQ_STATUS: Record<PreliquidationStatus, string> = {
  draft: 'Borrador', review: 'En aprobación', approved: 'Aprobada', returned: 'Devuelta',
};
export const PRELIQ_STATUS_CLASS: Record<PreliquidationStatus, string> = {
  draft: 'lr-status lr-status-off', review: 'lr-status lr-status-warn', approved: 'lr-status', returned: 'lr-status lr-status-warn',
};
export const ACTIONS: Record<ReadingAction, string> = {
  measured: 'Usar km medido', validated: 'Validado con soporte', adjusted: 'Ajustar km', excluded: 'Excluir del periodo',
};
export const MONTHS = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'];

export function periodLabel(period: string): string {
  const [y, m] = period.split('-').map(Number);
  const name = MONTHS[m - 1] ?? '';
  return name.charAt(0).toUpperCase() + name.slice(1) + ' ' + y;
}

export function shiftPeriod(period: string, n: number): string {
  const [y, m] = period.split('-').map(Number);
  const d = new Date(y, m - 1 + n, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

export function currentPeriod(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

/** '2026-11-30' -> '30 nov 2026' (dates come from the API without time zone). */
export function day(iso?: string | null): string {
  if (!iso) return '—';
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number);
  return `${d} ${MONTHS[m - 1].slice(0, 3)} ${y}`;
}
