"use client";

// Staff console shell: makes sure the user is signed in, loads /v1/me, then renders
// the header and the tabs that the user's roles allow.

import {
  ClipboardCheck,
  Headset,
  LogOut,
  MessagesSquare,
  ScrollText,
  Settings,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useState } from "react";
import AppHeader from "@/components/AppHeader";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Loading } from "@/components/ui/states";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { getMe, type Me, type Role } from "@/lib/api";
import { logout } from "@/lib/oidc";
import ApprovalsTab from "./ApprovalsTab";
import AuditTab from "./AuditTab";
import {
  ConsoleProvider,
  RedirectingToLogin,
  callWithToken,
  describeError,
} from "./ConsoleContext";
import ConversationsTab from "./ConversationsTab";
import HandoffsTab from "./HandoffsTab";
import SettingsTab from "./SettingsTab";

type TabKey = "approvals" | "conversations" | "handoffs" | "audit" | "settings";

interface TabDef {
  key: TabKey;
  label: string;
  icon: LucideIcon;
  /** Roles allowed to see the tab; undefined = everyone signed in. */
  roles?: Role[];
  render: () => React.ReactNode;
}

const TABS: TabDef[] = [
  { key: "approvals", label: "Approvals", icon: ClipboardCheck, render: () => <ApprovalsTab /> },
  {
    key: "conversations",
    label: "Conversations",
    icon: MessagesSquare,
    render: () => <ConversationsTab />,
  },
  { key: "handoffs", label: "Handoffs", icon: Headset, render: () => <HandoffsTab /> },
  {
    key: "audit",
    label: "Audit log",
    icon: ScrollText,
    roles: ["supervisor", "admin"],
    render: () => <AuditTab />,
  },
  {
    key: "settings",
    label: "Settings",
    icon: Settings,
    roles: ["admin"],
    render: () => <SettingsTab />,
  },
];

export default function ConsoleApp() {
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    // callWithToken redirects to the IdP if there is no valid token.
    callWithToken(getMe)
      .then(setMe)
      .catch((err) => {
        if (!(err instanceof RedirectingToLogin)) setError(describeError(err));
      });
  }, []);

  if (error) {
    return (
      <>
        <AppHeader />
        <main id="main" className="mx-auto max-w-md px-4 py-16">
          <Card className="p-6">
            <h1 className="text-lg font-semibold">We couldn&apos;t open the console</h1>
            <Alert tone="danger" className="mt-4">
              {error}
            </Alert>
            <Button className="mt-6" onClick={() => logout()}>
              <LogOut /> Sign out and try again
            </Button>
          </Card>
        </main>
      </>
    );
  }

  if (!me) {
    return (
      <>
        <AppHeader />
        <main id="main" className="flex justify-center px-4 py-16">
          <Loading label="Checking your session…" />
        </main>
      </>
    );
  }

  const visibleTabs = TABS.filter((t) => !t.roles || t.roles.some((r) => me.roles.includes(r)));
  const displayName = me.name || me.username;

  return (
    <ConsoleProvider me={me}>
      <AppHeader>
        <div className="hidden items-center gap-2 text-right md:flex">
          <div className="leading-tight">
            <p className="text-sm font-medium" data-testid="user-name">
              {displayName}
            </p>
            <p className="text-xs text-muted">
              {me.roles.length ? me.roles.join(", ") : "no roles"}
            </p>
          </div>
        </div>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => logout()}
          data-testid="logout"
          aria-label="Sign out"
        >
          <LogOut /> <span className="hidden sm:inline">Sign out</span>
        </Button>
      </AppHeader>

      <main id="main" className="mx-auto max-w-6xl px-4 py-6 sm:px-6 sm:py-8">
        <div className="mb-6 flex flex-wrap items-center gap-2">
          <h1 className="text-2xl font-semibold tracking-tight">Support console</h1>
          <Badge tone="accent" data-testid="tenant-name">
            {me.tenant_name}
          </Badge>
          <span className="text-sm text-muted md:hidden">
            · {displayName} ({me.roles.join(", ") || "no roles"})
          </span>
        </div>

        <Tabs defaultValue="approvals">
          <TabsList aria-label="Console sections">
            {visibleTabs.map((t) => (
              <TabsTrigger key={t.key} value={t.key} data-testid={`tab-${t.key}`}>
                <t.icon aria-hidden /> {t.label}
              </TabsTrigger>
            ))}
          </TabsList>
          {visibleTabs.map((t) => (
            <TabsContent key={t.key} value={t.key} className="pt-6 focus-visible:outline-none">
              {t.render()}
            </TabsContent>
          ))}
        </Tabs>
      </main>
    </ConsoleProvider>
  );
}
