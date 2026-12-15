import ClientEditor from '@/modules/billing/components/ClientEditor';

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ClientEditor id={Number(id)} />;
}
