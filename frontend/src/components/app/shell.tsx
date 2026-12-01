"use client";

import { useQuery } from "@tanstack/react-query";
import {
  BarChart3,
  Building2,
  Check,
  ChevronsUpDown,
  CreditCard,
  FileSearch,
  FlaskConical,
  Inbox,
  KanbanSquare,
  LayoutDashboard,
  LogOut,
  Megaphone,
  Menu,
  Plug,
  Plus,
  Search,
  Settings,
  Users,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { LogoMark } from "@/components/logo";
import { ThemeToggle } from "@/components/theme-toggle";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { api, errorMessage, setWorkspaceId } from "@/lib/api";
import { initials } from "@/lib/format";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

const NAV = [
  { href: "/app", label: "Overview", icon: LayoutDashboard, exact: true },
  { href: "/app/find-leads", label: "Find Leads", icon: Search },
  { href: "/app/companies", label: "Companies", icon: Building2 },
  { href: "/app/contacts", label: "Contacts", icon: Users },
  { href: "/app/research", label: "AI Research", icon: FileSearch },
  { href: "/app/campaigns", label: "Campaigns", icon: Megaphone },
  { href: "/app/inbox", label: "Inbox", icon: Inbox, badge: "inbox" as const },
  { href: "/app/pipeline", label: "Sales Pipeline", icon: KanbanSquare },
  { href: "/app/analytics", label: "Analytics", icon: BarChart3 },
];
const NAV_BOTTOM = [
  { href: "/app/integrations", label: "Integrations", icon: Plug },
  { href: "/app/billing", label: "Billing", icon: CreditCard },
  { href: "/app/settings", label: "Settings", icon: Settings },
];

function NavLinks({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const { workspaceId } = useSession();
  const setup = useQuery({
    queryKey: ["setup", workspaceId],
    queryFn: () => api<{ replies_needing_review: number }>("/analytics/setup"),
    refetchInterval: 60_000,
  });
  const review = setup.data?.replies_needing_review ?? 0;

  const item = (n: (typeof NAV)[number] | (typeof NAV_BOTTOM)[number]) => {
    const active = "exact" in n && n.exact ? pathname === n.href : pathname === n.href || pathname.startsWith(n.href + "/");
    return (
      <Link
        key={n.href}
        href={n.href}
        onClick={onNavigate}
        aria-current={active ? "page" : undefined}
        className={cn(
          "flex items-center gap-2.5 rounded-md px-2.5 py-1.5 text-sm text-sidebar-foreground/75 transition-colors hover:bg-sidebar-accent hover:text-sidebar-accent-foreground",
          active && "bg-sidebar-accent font-medium text-sidebar-accent-foreground",
        )}
      >
        <n.icon className="size-4" />
        <span className="flex-1">{n.label}</span>
        {"badge" in n && n.badge === "inbox" && review > 0 && (
          <span className="rounded-full bg-primary px-1.5 text-[11px] font-medium text-primary-foreground tabular-nums">{review}</span>
        )}
      </Link>
    );
  };

  return (
    <div className="flex flex-1 flex-col justify-between gap-6 overflow-y-auto px-3 py-2">
      <nav className="space-y-0.5">{NAV.map(item)}</nav>
      <nav className="space-y-0.5">{NAV_BOTTOM.map(item)}</nav>
    </div>
  );
}

function WorkspaceSwitcher() {
  const { session, workspace, workspaceId, switchWorkspace, can } = useSession();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const router = useRouter();
  const current = session.workspaces.find((w) => w.id === workspaceId);

  async function create() {
    setBusy(true);
    try {
      const ws = await api<{ id: string }>("/workspace/create", { method: "POST", body: { name } });
      setOpen(false);
      setWorkspaceId(ws.id);
      window.location.href = "/app";
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger
          render={
            <button className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left hover:bg-sidebar-accent" />
          }
        >
          <div className="flex size-7 items-center justify-center rounded-md bg-primary/10 text-xs font-semibold text-primary">
            {initials(current?.name ?? "W")}
          </div>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium">{workspace?.name ?? current?.name ?? "Workspace"}</p>
            <p className="truncate text-xs text-muted-foreground">{current?.organization_name}</p>
          </div>
          <ChevronsUpDown className="size-4 text-muted-foreground" />
        </DropdownMenuTrigger>
        <DropdownMenuContent className="w-60" align="start">
          <DropdownMenuGroup>
            <DropdownMenuLabel>Workspaces</DropdownMenuLabel>
            {session.workspaces.map((w) => (
              <DropdownMenuItem
                key={w.id}
                onClick={() => {
                  if (w.id !== workspaceId) {
                    switchWorkspace(w.id);
                    router.push("/app");
                  }
                }}
              >
                <span className="flex-1 truncate">{w.name}</span>
                {w.id === workspaceId && <Check className="size-4" />}
              </DropdownMenuItem>
            ))}
          </DropdownMenuGroup>
          {can("admin") && (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem onClick={() => setOpen(true)}>
                <Plus /> New workspace
              </DropdownMenuItem>
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>New workspace</DialogTitle>
          </DialogHeader>
          <p className="text-sm text-muted-foreground">
            Workspaces keep leads, campaigns and replies fully separate — useful for separate brands or agency clients.
          </p>
          <Input placeholder="Workspace name" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)}>Cancel</Button>
            <Button onClick={create} disabled={!name.trim() || busy}>Create</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

function UserMenu() {
  const { session } = useSession();
  async function logout() {
    try {
      await api("/auth/logout", { method: "POST", noWorkspace: true });
    } finally {
      setWorkspaceId(null);
      window.location.href = "/login";
    }
  }
  return (
    <DropdownMenu>
      <DropdownMenuTrigger render={<Button variant="ghost" size="icon" className="rounded-full" aria-label="Account menu" />}>
        <Avatar size="sm">
          <AvatarFallback>{initials(session.user.full_name || session.user.email)}</AvatarFallback>
        </Avatar>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-56">
        <DropdownMenuGroup>
          <DropdownMenuLabel>
            <p className="truncate text-sm font-medium text-foreground">{session.user.full_name}</p>
            <p className="truncate text-xs font-normal">{session.user.email}</p>
          </DropdownMenuLabel>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuItem render={<Link href="/app/settings?tab=account" />}>
          <Settings /> Account settings
        </DropdownMenuItem>
        <DropdownMenuItem onClick={logout}>
          <LogOut /> Sign out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function EnvironmentBanner() {
  const { workspace } = useSession();
  if (!workspace) return null;
  const notes: string[] = [];
  if (workspace.ai_mode === "simulated") notes.push("AI agents are simulated (no ANTHROPIC_API_KEY)");
  if (workspace.ai_mode === "unconfigured") notes.push("AI is not configured");
  if (workspace.email_transport === "dev_sink") notes.push("emails are captured by the development sink and never delivered");
  if (!notes.length) return null;
  return (
    <div className="flex items-center gap-2 border-b border-sky-500/20 bg-sky-500/10 px-4 py-1.5 text-xs text-sky-800 dark:text-sky-300">
      <FlaskConical className="size-3.5 shrink-0" />
      <span>
        <b className="font-medium">{workspace.environment === "production" ? "Configuration" : "Development mode"}:</b> {notes.join("; ")}.
        Simulated output is labelled and excluded from measured analytics.
      </span>
    </div>
  );
}

function SidebarBody({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <>
      <div className="flex h-14 items-center gap-2 px-4">
        <LogoMark className="size-6" />
        <span className="font-semibold tracking-tight">OutreachOS</span>
      </div>
      <div className="px-3 pb-2">
        <WorkspaceSwitcher />
      </div>
      <NavLinks onNavigate={onNavigate} />
    </>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const [mobileOpen, setMobileOpen] = useState(false);
  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col border-r bg-sidebar text-sidebar-foreground lg:flex">
        <SidebarBody />
      </aside>
      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <SheetContent side="left" className="w-64 bg-sidebar p-0">
          <SheetTitle className="sr-only">Navigation</SheetTitle>
          <div className="flex h-full flex-col">
            <SidebarBody onNavigate={() => setMobileOpen(false)} />
          </div>
        </SheetContent>
      </Sheet>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center justify-between gap-2 border-b bg-background/85 px-4 backdrop-blur lg:px-6">
          <Button variant="ghost" size="icon" className="lg:hidden" onClick={() => setMobileOpen(true)} aria-label="Open navigation">
            <Menu />
          </Button>
          <div className="flex-1" />
          <div className="flex items-center gap-1">
            <ThemeToggle />
            <UserMenu />
          </div>
        </header>
        <EnvironmentBanner />
        <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 lg:px-8 lg:py-8">{children}</main>
      </div>
    </div>
  );
}
