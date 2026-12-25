import type { Metadata } from "next";
import ConsoleApp from "@/components/console/ConsoleApp";

export const metadata: Metadata = { title: "Support console" };

export default function ConsolePage() {
  return <ConsoleApp />;
}
