'use client';
// Billing API client. The platform passes the user's token through <BillingProvider getToken={...}>,
// exactly like the quoting module; the module does not handle login.
import { createContext, useContext, useMemo, type ReactNode } from 'react';
import { ApiError, type ApiConfig } from '../quoting/api';
import type { AcceptedQuote, BillingUser, ClientConditions, ClientDetail, ClientSummary, HistoryEvent, LccFleet, OverviewRow,
  Preliquidation, ReadingChange, Vehicle } from './types';

function errorMessage(body: unknown, status: number): string {
  if (body && typeof body === 'object') {
    const b = body as Record<string, unknown>;
    if (typeof b.detail === 'string') return b.detail;
    const first = Object.entries(b)[0];
    if (first) return `${first[0]}: ${Array.isArray(first[1]) ? first[1].join(' ') : JSON.stringify(first[1])}`;
  }
  return status === 401 || status === 403 ? 'No tienes permiso para esta acción.' : 'No se pudo completar la solicitud.';
}

export function createBillingApi(cfg: ApiConfig) {
  const base = cfg.baseUrl.replace(/\/$/, '');
  async function raw(path: string, init: RequestInit = {}): Promise<Response> {
    const token = await cfg.getToken();
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (typeof init.body === 'string') headers['Content-Type'] = 'application/json';
    if (token) headers.Authorization = `${cfg.scheme ?? 'Token'} ${token}`;
    const r = await fetch(base + path, { ...init, headers });
    if (r.status === 401) cfg.onUnauthorized?.();
    return r;
  }
  async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const r = await raw(path, init);
    const text = await r.text();
    let body: unknown = null;
    try { body = text ? JSON.parse(text) : null; } catch {
      throw new ApiError(r.status, r.status >= 500
        ? `No se pudo conectar con el servidor de facturación (error ${r.status}). Revisa que el backend esté en funcionamiento.`
        : `Respuesta inesperada del servidor (error ${r.status}).`, text);
    }
    if (!r.ok) throw new ApiError(r.status, errorMessage(body, r.status), body);
    return body as T;
  }
  const post = <T,>(path: string, body: unknown = {}) => request<T>(path, { method: 'POST', body: JSON.stringify(body) });
  const put = <T,>(path: string, body: unknown) => request<T>(path, { method: 'PUT', body: JSON.stringify(body) });
  const upload = <T,>(path: string, file: File, extra: Record<string, string | number> = {}) => {
    const form = new FormData();
    form.append('file', file);
    Object.entries(extra).forEach(([k, v]) => form.append(k, String(v)));
    return request<T>(path, { method: 'POST', body: form });
  };
  async function file(path: string): Promise<{ name: string; blob: Blob }> {
    const r = await raw(path);
    if (!r.ok) throw new ApiError(r.status, 'No se pudo descargar el archivo.');
    const m = /filename="([^"]+)"/.exec(r.headers.get('Content-Disposition') ?? '');
    return { name: m ? m[1] : 'archivo.csv', blob: await r.blob() };
  }

  return {
    me: () => request<BillingUser>('/me/'),
    clients: (q = '', status = '') => request<ClientSummary[]>(`/clients/?${new URLSearchParams({ q, status })}`),
    client: (id: number | string) => request<ClientDetail>(`/clients/${id}/`),
    createClient: (data: Partial<ClientConditions>) => post<ClientDetail>('/clients/', data),
    updateClient: (id: number, data: Partial<ClientConditions> & { version: number }) => put<ClientDetail>(`/clients/${id}/`, data),
    acceptedQuotes: () => request<AcceptedQuote[]>('/clients/from-quote/'),
    createFromQuote: (quote: number) => post<ClientDetail>('/clients/from-quote/', { quote }),
    vehicles: (id: number) => request<{ version: number; vehicles: Vehicle[] }>(`/clients/${id}/vehicles/`),
    saveVehicles: (id: number, vehicles: Vehicle[], version: number, source: 'lcc' | 'file' | 'manual' = 'manual') =>
      put<{ vehicles: number; removed: number; version: number }>(`/clients/${id}/vehicles/`, { vehicles, version, source }),
    fleetFromLcc: (id: number) => request<LccFleet>(`/clients/${id}/vehicles/lcc/`),
    readFleetFile: (id: number, f: File) => upload<{ vehicles: Vehicle[] }>(`/clients/${id}/vehicles/upload/`, f),
    fleetTemplate: (id: number) => file(`/clients/${id}/vehicles/template/`),
    activate: (id: number, version: number) => post<ClientDetail>(`/clients/${id}/activate/`, { version }),
    setStatus: (id: number, status: string, version: number, note = '') => post<ClientDetail>(`/clients/${id}/status/`, { status, version, note }),
    history: (id: number) => request<HistoryEvent[]>(`/clients/${id}/history/`),
    overview: (period: string) => request<{ period: string; rows: OverviewRow[] }>(`/periods/?period=${encodeURIComponent(period)}`),
    openPreliquidation: (client: number, period: string) => post<{ id: number }>('/preliquidations/', { client, period }),
    preliquidation: (id: number | string) => request<Preliquidation>(`/preliquidations/${id}/`),
    fetchGps: (id: number, version: number) => post<Preliquidation>(`/preliquidations/${id}/gps/`, { version }),
    uploadKm: (id: number, f: File, version: number) => upload<Preliquidation>(`/preliquidations/${id}/upload/`, f, { version }),
    kmTemplate: (id: number) => file(`/preliquidations/${id}/template/`),
    breakdownFile: (id: number) => file(`/preliquidations/${id}/breakdown/`),
    sendBreakdown: (id: number, to: string[], message: string) =>
      post<Preliquidation>(`/preliquidations/${id}/breakdown/send/`, { to, message }),
    saveReadings: (id: number, changes: ReadingChange[], version: number) =>
      post<Preliquidation>(`/preliquidations/${id}/readings/`, { changes, version }),
    submit: (id: number, version: number) => post<Preliquidation>(`/preliquidations/${id}/submit/`, { version }),
    approve: (id: number, version: number) => post<Preliquidation>(`/preliquidations/${id}/approve/`, { version }),
    returnToDraft: (id: number, comment: string, version: number) => post<Preliquidation>(`/preliquidations/${id}/return/`, { comment, version }),
    reopen: (id: number, comment: string, version: number) => post<Preliquidation>(`/preliquidations/${id}/reopen/`, { comment, version }),
  };
}

export type BillingApi = ReturnType<typeof createBillingApi>;

const BillingContext = createContext<{ api: BillingApi; clientsPath: string; billingPath: string } | null>(null);

export function BillingProvider({ children, clientsPath = '/clients', billingPath = '/billing', ...cfg }:
  ApiConfig & { children: ReactNode; clientsPath?: string; billingPath?: string }) {
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const api = useMemo(() => createBillingApi(cfg), [cfg.baseUrl, cfg.getToken, cfg.scheme, cfg.onUnauthorized]);
  return <BillingContext.Provider value={{ api, clientsPath, billingPath }}>{children}</BillingContext.Provider>;
}

export function useBilling() {
  const ctx = useContext(BillingContext);
  if (!ctx) throw new Error('Wrap the billing pages in <BillingProvider>.');
  return ctx;
}

export { ApiError };
