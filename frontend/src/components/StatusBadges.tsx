import { Badge } from "@/components/ui/badge";
import { ROLE_LABELS } from "@/lib/constants";
import type { RoleName } from "@/types/api";

export function PriorityBadge({ priority }: { priority?: string | null }) {
  const p = (priority || "P3").toUpperCase();
  if (p === "P1") return <Badge variant="destructive">P1 · Critical</Badge>;
  if (p === "P2") return <Badge variant="warning">P2 · High</Badge>;
  if (p === "P3") return <Badge variant="info">P3 · Medium</Badge>;
  return <Badge variant="secondary">{p} · Low</Badge>;
}

export function RiskBadge({ risk }: { risk?: string | null }) {
  const r = (risk || "medium").toLowerCase();
  if (r === "critical") return <Badge variant="destructive">Critical Risk</Badge>;
  if (r === "high") return <Badge variant="warning">High Risk</Badge>;
  if (r === "medium") return <Badge variant="info">Medium Risk</Badge>;
  return <Badge variant="success">Low Risk</Badge>;
}

export function StatusBadge({ status }: { status?: string | null }) {
  const s = (status || "open").toLowerCase();
  switch (s) {
    case "resolved":
    case "closed":
    case "completed":
    case "approved":
    case "consumed":
    case "executed":
    case "success":
    case "verified_resolved":
    case "healthy":
    case "running":
      return <Badge variant="success">{s.replace(/_/g, " ")}</Badge>;
    case "awaiting_approval":
    case "pending":
    case "pending_approval":
    case "paused_for_approval":
    case "awaiting_user_confirmation":
    case "modification_requested":
    case "degraded":
    case "partially_resolved":
      return <Badge variant="warning">{s.replace(/_/g, " ")}</Badge>;
    case "failed":
    case "rejected":
    case "expired":
    case "stopped":
    case "locked":
    case "error":
    case "denied":
      return <Badge variant="destructive">{s.replace(/_/g, " ")}</Badge>;
    case "investigating":
    case "reopened":
      return <Badge variant="info">{s.replace(/_/g, " ")}</Badge>;
    default:
      return <Badge variant="secondary">{s.replace(/_/g, " ")}</Badge>;
  }
}

export function RoleBadge({ role }: { role?: RoleName | string | null }) {
  if (!role) return <Badge variant="secondary">Unknown</Badge>;
  const label = ROLE_LABELS[role as RoleName] ?? role;
  if (role === "administrator") return <Badge variant="purple">{label}</Badge>;
  if (role === "it_support_engineer") return <Badge variant="info">{label}</Badge>;
  return <Badge variant="secondary">{label}</Badge>;
}

export function SimulatedBadge({ className }: { className?: string }) {
  return (
    <Badge
      variant="outline"
      className={`border-amber-300 bg-amber-50/90 text-amber-800 font-mono text-[10px] uppercase tracking-wide ${className ?? ""}`}
    >
      [SIMULATED]
    </Badge>
  );
}
