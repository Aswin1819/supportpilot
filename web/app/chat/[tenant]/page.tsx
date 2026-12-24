import ChatWidget from "@/components/chat/ChatWidget";

// In Next.js 15+, route params are a Promise in server components.
export default async function ChatPage({
  params,
}: {
  params: Promise<{ tenant: string }>;
}) {
  const { tenant } = await params;
  return <ChatWidget tenant={tenant} />;
}
