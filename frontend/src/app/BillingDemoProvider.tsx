'use client';
// DEVELOPMENT ONLY: reuses the token the quoting demo stores in the browser.
// In the platform, replace it with its own provider, which passes the session token:
//   <BillingProvider baseUrl="/api/billing" getToken={() => session.token} onUnauthorized={goToLogin}>
import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { BillingProvider } from '@/modules/billing/api';
import DemoProvider from './quotes/DemoProvider';

const API = process.env.NEXT_PUBLIC_BILLING_API ?? '/api/billing';
const STORAGE_KEY = 'quoting-demo-token';

function Inner({ children }: { children: ReactNode }) {
  const [token, setToken] = useState<string | null>(null);
  useEffect(() => { try { setToken(localStorage.getItem(STORAGE_KEY)); } catch {} }, []);
  const getToken = useCallback(() => token, [token]);
  const onUnauthorized = useCallback(() => { try { localStorage.removeItem(STORAGE_KEY); } catch {} window.location.reload(); }, []);
  if (!token) return null;
  return <BillingProvider baseUrl={API} getToken={getToken} onUnauthorized={onUnauthorized}>{children}</BillingProvider>;
}

export default function BillingDemoProvider({ children }: { children: ReactNode }) {
  // DemoProvider asks for the token (and shows the development bar); Inner reads the same stored token.
  return <DemoProvider><Inner>{children}</Inner></DemoProvider>;
}
