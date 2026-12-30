import React, { useState } from "react";
import {
  Activity,
  Bot,
  CheckSquare,
  FileSearch,
  LayoutDashboard,
  LogOut,
  Menu,
  MessageSquare,
  Settings,
  ShieldAlert,
  Ticket,
  X,
} from "lucide-react";
import { RoleBadge } from "@/components/StatusBadges";
import { Button } from "@/components/ui/button";
import { isStaffRole } from "@/lib/constants";
import { cn } from "@/lib/utils";
import type { HealthResponse, User } from "@/types/api";

export type NavSection =
  | "dashboard"
  | "tickets"
  | "approvals"
  | "audit"
  | "chat"
  | "admin";

interface LayoutProps {
  user: User;
  currentPath: string;
  onNavigate: (path: string) => void;
  onLogout: () => void;
  pendingApprovalsCount: number;
  health: HealthResponse | null;
  healthError: boolean;
  children: React.ReactNode;
}

interface NavItem {
  id: NavSection;
  label: string;
  path: string;
  icon: React.ComponentType<{ className?: string }>;
  staffOnly?: boolean;
}

const NAV_ITEMS: NavItem[] = [
  { id: "dashboard", label: "Operations Dashboard", path: "/dashboard", icon: LayoutDashboard },
  { id: "tickets", label: "Incidents & Tickets", path: "/tickets", icon: Ticket },
  {
    id: "approvals",
    label: "Approval Centre",
    path: "/approvals",
    icon: CheckSquare,
    staffOnly: true,
  },
  {
    id: "audit",
    label: "Audit Logs",
    path: "/audit",
    icon: FileSearch,
    staffOnly: true,
  },
  { id: "chat", label: "AI Support Assistant", path: "/chat", icon: MessageSquare },
  {
    id: "admin",
    label: "Policy & Infra",
    path: "/admin",
    icon: Settings,
    staffOnly: true,
  },
];

function getActiveSection(path: string): NavSection {
  if (path.startsWith("/tickets")) return "tickets";
  if (path.startsWith("/approvals")) return "approvals";
  if (path.startsWith("/audit")) return "audit";
  if (path.startsWith("/chat")) return "chat";
  if (path.startsWith("/admin")) return "admin";
  return "dashboard";
}

function getPageTitle(path: string): string {
  if (path.startsWith("/tickets/")) return "AI Investigation Workspace";
  if (path.startsWith("/tickets")) return "Incidents & Support Tickets";
  if (path.startsWith("/approvals")) return "Human Approval Centre";
  if (path.startsWith("/audit")) return "Security & Operational Audit Logs";
  if (path.startsWith("/chat")) return "Authorized AI Support Assistant";
  if (path.startsWith("/admin")) return "Policy Governance & Simulated Infrastructure";
  return "ITSM Operations Dashboard";
}

export function Layout({
  user,
  currentPath,
  onNavigate,
  onLogout,
  pendingApprovalsCount,
  health,
  healthError,
  children,
}: LayoutProps) {
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const staff = isStaffRole(user.role);
  const activeSection = getActiveSection(currentPath);
  const visibleNavItems = NAV_ITEMS.filter((item) => !item.staffOnly || staff);

  const isHealthy =
    !healthError &&
    health !== null &&
    ["ok", "healthy"].includes((health.status || "").toLowerCase());
  const isRedisUp = !health || health.redis === "ok";
  const isAiConfigured = !health || health.gemini_configured;
  const isFullyHealthy = isHealthy && isRedisUp && isAiConfigured;
  const healthLabel = !isHealthy
    ? "API Degraded"
    : !isAiConfigured
      ? "Fallback AI Mode"
      : !isRedisUp
        ? "Healthy (No Redis)"
        : "System Healthy";
  const healthDotColor = !isHealthy
    ? "bg-red-500"
    : isFullyHealthy
      ? "bg-emerald-500"
      : "bg-amber-500";

  const handleNavClick = (path: string) => {
    setMobileMenuOpen(false);
    onNavigate(path);
  };

  const sidebarContent = (
    <div className="flex h-full flex-col bg-slate-900 text-slate-100">
      <div className="flex h-14 items-center justify-between border-b border-slate-800 px-4">
        <button
          type="button"
          onClick={() => handleNavClick("/dashboard")}
          className="flex items-center gap-2.5 text-left focus:outline-none"
        >
          <div className="flex h-8 w-8 items-center justify-center rounded-md bg-blue-600 text-white shadow-sm">
            <Bot className="h-5 w-5" />
          </div>
          <div>
            <div className="text-sm font-semibold tracking-tight text-white">
              AegisOps ITSM
            </div>
            <div className="text-[11px] text-slate-400">Enterprise AI Ops</div>
          </div>
        </button>
        <button
          type="button"
          className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white lg:hidden"
          onClick={() => setMobileMenuOpen(false)}
          aria-label="Close navigation menu"
        >
          <X className="h-5 w-5" />
        </button>
      </div>

      <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-4">
        <div className="px-2 pb-2 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
          IT Service Management
        </div>
        {visibleNavItems.map((item) => {
          const Icon = item.icon;
          const active = activeSection === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => handleNavClick(item.path)}
              className={cn(
                "flex w-full items-center justify-between rounded-md px-3 py-2 text-sm font-medium transition-colors",
                active
                  ? "bg-blue-600 text-white shadow-sm"
                  : "text-slate-300 hover:bg-slate-800 hover:text-white"
              )}
            >
              <span className="flex items-center gap-2.5">
                <Icon className="h-4 w-4 shrink-0" />
                <span>{item.label}</span>
              </span>
              {item.id === "approvals" && pendingApprovalsCount > 0 && (
                <span
                  className={cn(
                    "ml-2 inline-flex min-w-[20px] items-center justify-center rounded-full px-1.5 py-0.5 text-[11px] font-semibold",
                    active
                      ? "bg-white text-blue-700"
                      : "bg-amber-500 text-slate-950"
                  )}
                >
                  {pendingApprovalsCount}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      <div className="border-t border-slate-800 p-3 space-y-2">
        <div className="rounded-md bg-slate-800/70 px-3 py-2.5 text-xs">
          <div className="font-medium text-slate-100 truncate">{user.full_name}</div>
          <div className="text-[11px] text-slate-400 truncate">{user.email}</div>
          <div className="mt-1.5 flex items-center justify-between gap-2">
            <span className="text-[11px] text-slate-400 truncate">
              {user.department || "Enterprise IT"}
            </span>
          </div>
        </div>
        <button
          type="button"
          onClick={onLogout}
          className="flex w-full items-center gap-2 rounded-md px-3 py-2 text-xs font-medium text-slate-300 hover:bg-slate-800 hover:text-white transition-colors"
        >
          <LogOut className="h-4 w-4" />
          Sign Out
        </button>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 flex">
      {/* Desktop Sidebar */}
      <aside className="hidden lg:block lg:w-64 lg:shrink-0 border-r border-slate-200">
        <div className="sticky top-0 h-screen">{sidebarContent}</div>
      </aside>

      {/* Mobile Drawer */}
      {mobileMenuOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div
            className="fixed inset-0 bg-slate-900/60"
            onClick={() => setMobileMenuOpen(false)}
          />
          <aside className="relative z-10 w-64 max-w-[80vw] h-full shadow-xl">
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main Content */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center justify-between gap-3 border-b border-slate-200 bg-white px-4 sm:px-6">
          <div className="flex items-center gap-3 min-w-0">
            <Button
              variant="ghost"
              size="icon"
              className="lg:hidden shrink-0"
              onClick={() => setMobileMenuOpen(true)}
              aria-label="Open navigation menu"
            >
              <Menu className="h-5 w-5" />
            </Button>
            <h1 className="text-sm sm:text-base font-semibold text-slate-900 truncate">
              {getPageTitle(currentPath)}
            </h1>
          </div>

          <div className="flex items-center gap-2.5 sm:gap-3 shrink-0">
            {/* System Health Indicator */}
            <div
              className="hidden sm:inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs text-slate-700"
              title={
                health
                  ? `API: ${health.status} | DB: ${health.database ?? "ok"} | Redis: ${health.redis ?? "unknown"} | Gemini: ${health.gemini_configured ? "configured" : "fallback mode"}`
                  : "Checking backend health"
              }
            >
              <span
                className={cn(
                  "h-2 w-2 rounded-full",
                  healthDotColor
                )}
              />
              <Activity className="h-3.5 w-3.5 text-slate-500" />
              <span className="font-medium">{healthLabel}</span>
            </div>

            {/* Pending Approvals Alert Pill */}
            {staff && pendingApprovalsCount > 0 && (
              <button
                type="button"
                onClick={() => onNavigate("/approvals")}
                className="inline-flex items-center gap-1.5 rounded-full border border-amber-300 bg-amber-50 px-2.5 py-1 text-xs font-medium text-amber-900 hover:bg-amber-100 transition-colors"
              >
                <ShieldAlert className="h-3.5 w-3.5 text-amber-600" />
                <span>
                  {pendingApprovalsCount} Pending Approval
                  {pendingApprovalsCount === 1 ? "" : "s"}
                </span>
              </button>
            )}

            <RoleBadge role={user.role} />
          </div>
        </header>

        <main className="flex-1 p-4 sm:p-6 max-w-[1440px] w-full mx-auto">
          {children}
        </main>
      </div>
    </div>
  );
}
