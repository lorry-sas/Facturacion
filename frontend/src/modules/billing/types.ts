// Shapes of the billing API (backend/billing/serializers.py).

export type ClientStatus = 'draft' | 'review' | 'active' | 'suspended' | 'terminated';
export type Scheme = 'standard' | 'preferential';
export type KmSource = 'gps' | 'manual' | 'inspection';
export type Cutoff = 'end' | '25' | '20' | '15';
export type PreliquidationStatus = 'draft' | 'review' | 'approved' | 'returned';
export type ReadingAction = 'measured' | 'validated' | 'adjusted' | 'excluded';

export interface BillingUser { id: number; name: string; canActivate: boolean; canApprove: boolean }

export interface Contact { name: string; title: string; phone: string; email: string }
export type ContactRole = 'operations' | 'billing' | 'collections';

export interface TariffLine {
  id?: number | null;
  label?: string;
  size: string;
  kind: 'original' | 'retread' | '';
  tires: number;
  kmPerMonth: number;
  rates: Record<string, number | null>;
}

/** Editable commercial conditions (same keys the API receives). */
export interface ClientConditions {
  name: string; taxId: string; lccClientId: string; city: string; address: string; sector: string; contractSignedOn: string | null;
  contacts: Record<ContactRole, Contact>;
  scheme: Scheme; softwarePct: number; financeApprovedScheme: boolean; vatRate: number;
  kmSource: KmSource; startDate: string | null; termMonths: number; renewalMonths: number; noticeDays: number;
  ipcMonth: number; cutoff: Cutoff; invoiceDays: number; paymentDays: number; suspensionDays: number;
  reinstallFee: number; gpsPenalty: number; penaltyPct: number; takeOrPayKm: number;
  kmFrom: number; kmTo: number; kmStep: number;
  maxKmPerDay: number; deviationPct: number; noSignalDays: number;
  invoiceEmail: string; poRequired: boolean; poNumber: string; costCenter: string;
  withholdingPct: number; icaPerMille: number; vatWithholdingPct: number; invoiceNotes: string;
  lines: TariffLine[];
}

export interface Check { label: string; ok: boolean; hint: string }
export interface Readiness { checks: Check[]; warnings: { label: string; hint: string }[]; ok: number; total: number; ready: boolean }

export interface Amounts {
  subtotal: number; software: number; cpk: number; vat: number; total: number;
  withholding: number; ica: number; vatWithholding: number; net: number;
}

export interface Estimate extends Amounts {
  tires: number; tireKm: number; fleetAvgKm: number; tableRow: number | null; missingRates: number; steps: number[];
  takeOrPay?: boolean; takeOrPayKm?: number;
}

export interface ClientDetail extends ClientConditions {
  id: number; status: ClientStatus; statusLabel: string; version: number;
  quote: { id: number; number: string } | null; salesRep: string;
  billingStartedOn: string | null; activatedBy: string; activatedAt: string | null;
  vehicleCount: number; readiness: Readiness; estimate: Estimate;
  fleetSyncedAt: string | null; fleetProvider: { available: boolean; name: string; simulated: boolean };
  firstPeriod: { period: string; from: string; to: string; issue: string; due: string } | null;
  updatedAt: string; updatedBy: string;
}

export interface ClientSummary {
  id: number; name: string; taxId: string; city: string; status: ClientStatus; statusLabel: string;
  scheme: Scheme; kmSource: KmSource; tires: number; estimatedTotal: number; fleetAvgKm: number;
  readiness: { ok: number; total: number; ready: boolean }; quoteNumber: string; updatedAt: string;
}

export interface AcceptedQuote { id: number; number: string; clientName: string; taxId: string; acceptedAt: string; contractApproved: boolean }

export interface Vehicle { plate: string; type: string; tires: Record<string, number> }

/** Fleet as Lorry Control Center reports it, mapped to the client's tariff lines (nothing saved yet). */
export interface LccFleet {
  vehicles: Vehicle[]; unmatched: { plate: string; size: string; kind: string; count: number }[];
  duplicates: string[]; added: string[]; removed: string[]; changed: string[]; provider: string; simulated: boolean;
}

export interface HistoryEvent { id: number; action: string; message: string; user: string; at: string; period: string | null }

export interface Flag { severity: 'crit' | 'warn'; code: string; message: string }

export interface Reading {
  km: number | null; odometerStart: number | null; odometerEnd: number | null; days: number | null;
  noSignalDays: number | null; maxDayKm: number | null; note: string;
  action: ReadingAction; reason: string; adjustedKm: number | null;
}

export interface PreliqRow {
  plate: string; type: string; tires: number; km: number | null; kmPerDay: number | null; billableKm: number;
  expectedKm: number | null; expectedSource: string; flags: Flag[]; critical: boolean; warning: boolean;
  pending: boolean; action: ReadingAction; reading: Reading | null;
}

export interface PreliqAmounts extends Amounts {
  lines: { id: number; label: string; tires: number; tireKm: number; measuredTireKm?: number; rate: number | string | null; subtotal: number }[];
  fleetTires: number; fleetTireKm: number; fleetAvgKm: number; tableRow: number | null; totalKm: number;
  vehicles: number; billedVehicles: number; softwareShare: number;
  /** Absent in preliquidations approved before take or pay existed. */
  takeOrPay?: boolean; takeOrPayKm?: number; billedAvgKm?: number;
}

export interface Preliquidation {
  id: number; period: string; status: PreliquidationStatus; statusLabel: string; source: 'gps' | 'manual';
  editable: boolean; version: number;
  client: { id: number; name: string; taxId: string; status: ClientStatus; scheme: Scheme; vatRate: number;
    withholdingPct: number; icaPerMille: number; vatWithholdingPct: number; deviationPct: number;
    maxKmPerDay: number; noSignalDays: number };
  dates: { from: string; to: string; days: number; issue: string; due: string };
  load: { origin?: string; rows?: number; at?: string; file?: string; errors?: string[]; duplicates?: string[]; simulated?: boolean };
  rows: PreliqRow[]; outside: { plate: string; km: number | null }[];
  count: { critical: number; warning: number; ok: number; pending: number; adjusted: number; withData: number };
  missingRates: number; checks: Check[]; amounts: PreliqAmounts; frozen: boolean;
  submittedBy: string; submittedAt: string | null; approvedBy: string; approvedAt: string | null;
  gpsAvailable: boolean; canApprove: boolean; history: HistoryEvent[];
  breakdown: { recipients: string[]; lastSent: { at: string; user: string; to: string[] } | null };
  autoClose: { at: string; notes: string[]; todo: string[] } | null;
}

export interface OverviewRow {
  client: { id: number; name: string; taxId: string; status: ClientStatus; statusLabel: string; kmSource: KmSource; vehicles: number };
  preliquidation: { id: number; status: PreliquidationStatus; statusLabel: string; source: string } | null;
  total: number | null; counts: Preliquidation['count'] | null; canOpen: boolean;
}

export interface ReadingChange { plate: string; action: ReadingAction; reason: string; adjustedKm?: number | null }
