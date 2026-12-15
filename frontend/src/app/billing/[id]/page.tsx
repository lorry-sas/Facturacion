import PreliquidationView from '@/modules/billing/components/PreliquidationView';

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <PreliquidationView id={Number(id)} />;
}
