import { ArrowRight, Building2, MessageSquare, ShieldCheck, Users } from "lucide-react";
import Link from "next/link";
import AppHeader from "@/components/AppHeader";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";

const DEMO_STORES = [
  {
    slug: "acme",
    name: "Acme Outdoor Co.",
    blurb: "Tents, jackets and trail gear. Refunds up to $100 skip the approval queue.",
  },
  {
    slug: "globex",
    name: "Globex Home Goods",
    blurb: "Bedding and homeware. Same agent, separate data, and a $50 approval limit.",
  },
];

const FEATURES = [
  {
    icon: MessageSquare,
    title: "Answers with real order data",
    text: "Looks up orders and shipments, quotes the store's own policy, and cites it.",
  },
  {
    icon: ShieldCheck,
    title: "Refunds with guardrails",
    text: "The customer confirms every refund. Anything above the limit waits for a person.",
  },
  {
    icon: Users,
    title: "A console for your team",
    text: "Single sign-on, role-based approvals, human handoffs and a full audit log.",
  },
  {
    icon: Building2,
    title: "One agent, many stores",
    text: "Each store's data is isolated in the database with row-level security.",
  },
];

export default function LandingPage() {
  return (
    <>
      <AppHeader />
      <main id="main" className="mx-auto max-w-6xl px-4 py-12 sm:px-6 sm:py-16">
        <section className="max-w-3xl">
          <Badge tone="accent">Portfolio demo · fake stores, emulated Shopify and Stripe</Badge>
          <h1 className="mt-4 text-4xl font-semibold tracking-tight text-balance sm:text-5xl">
            AI customer support that knows when to ask a human
          </h1>
          <p className="mt-4 text-lg leading-8 text-muted">
            SupportPilot answers order, return and refund questions for e-commerce stores. It issues
            small refunds on its own and sends larger ones to your team for approval, with every
            step on the record.
          </p>
        </section>

        <section aria-labelledby="try" className="mt-12">
          <h2 id="try" className="text-sm font-semibold tracking-wide text-muted uppercase">
            Try it
          </h2>
          <div className="mt-4 grid gap-4 md:grid-cols-3">
            {DEMO_STORES.map((s) => (
              <Tile
                key={s.slug}
                href={`/chat/${s.slug}`}
                label="Customer chat"
                title={s.name}
                text={s.blurb}
                cta="Open chat"
              />
            ))}
            <Tile
              href="/console"
              label="For staff"
              title="Support console"
              text="Approve refunds, read conversations and handoffs, and check the audit log. Sign-in required."
              cta="Sign in"
            />
          </div>
        </section>

        <section aria-labelledby="how" className="mt-16">
          <h2 id="how" className="text-sm font-semibold tracking-wide text-muted uppercase">
            What it does
          </h2>
          <ul className="mt-4 grid gap-6 sm:grid-cols-2 lg:grid-cols-4">
            {FEATURES.map(({ icon: Icon, title, text }) => (
              <li key={title}>
                <div className="flex size-10 items-center justify-center rounded-lg bg-accent-soft text-accent-soft-foreground">
                  <Icon className="size-5" aria-hidden />
                </div>
                <p className="mt-4 font-semibold">{title}</p>
                <p className="mt-1 text-sm leading-6 text-muted">{text}</p>
              </li>
            ))}
          </ul>
        </section>
      </main>
    </>
  );
}

function Tile({
  href,
  label,
  title,
  text,
  cta,
}: {
  href: string;
  label: string;
  title: string;
  text: string;
  cta: string;
}) {
  return (
    <Link href={href} className="group rounded-lg">
      <Card className="flex h-full flex-col p-6 transition-colors group-hover:border-ring">
        <span className="text-xs font-semibold tracking-wide text-accent uppercase">{label}</span>
        <p className="mt-2 text-lg font-semibold">{title}</p>
        <p className="mt-2 flex-1 text-sm leading-6 text-muted">{text}</p>
        <span className="mt-4 inline-flex items-center gap-1 text-sm font-medium text-accent">
          {cta} <ArrowRight className="size-4 transition-transform group-hover:translate-x-0.5" />
        </span>
      </Card>
    </Link>
  );
}
