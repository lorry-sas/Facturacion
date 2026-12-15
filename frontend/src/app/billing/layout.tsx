import type { ReactNode } from 'react';
import BillingDemoProvider from '../BillingDemoProvider';

export const metadata = { title: 'Lorry · Facturación' };

export default function Layout({ children }: { children: ReactNode }) {
  return <BillingDemoProvider>{children}</BillingDemoProvider>;
}
