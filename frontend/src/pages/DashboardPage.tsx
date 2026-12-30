import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  Clock,
  FolderOpen,
  RefreshCw,
  ShieldAlert,
  Ticket as TicketIcon,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { PriorityBadge, StatusBadge } from "@/components/StatusBadges";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { ApiError, fetchDashboardSummary } from "@/lib/api";
import { getCategoryLabel, isStaffRole } from "@/lib/constants";
import { formatDateTime } from "@/lib/utils";
import type { DashboardSummary, DistributionBucket, User } from "@/types/api";

interface DashboardPageProps {
  user: User;
  onNavigate: (path: string) => void;
}

const PRIORITY_COLORS: Record<string, string> = {
  P1: "#B83227",
  P2: "#B7791F",
  P3: "#1D3557",
  P4: "#78756F",
};

const CATEGORY_COLORS = [
  "#111111",
  "#2D6A4F",
  "#1D3557",
  "#B7791F",
  "#B83227",
  "#57534E",
  "#4A6572",
  "#8B5E3C",
  "#6B7280",
  "#3F6254",
];

function normalizeBuckets(
  raw: DistributionBucket[] | Record<string, number> | undefined
): DistributionBucket[] {
  if (!raw) return [];
  if (Array.isArray(raw)) {
    return raw.map((item) => ({ name: String(item.name), count: Number(item.count) }));
  }
  return Object.entries(raw).map(([name, count]) => ({
    name,
    count: Number(count),
  }));
}

function formatMinutes(minutes: number | null | undefined): string {
  if (minutes === null || minutes === undefined || Number.isNaN(minutes)) return "—";
  if (minutes < 60) return `${Math.round(minutes)}m`;
  const hrs = Math.floor(minutes / 60);
  const rem = Math.round(minutes % 60);
  return `${hrs}h ${rem}m`;
}

export function DashboardPage({ user, onNavigate }: DashboardPageProps) {
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const staff = isStaffRole(user.role);

  const loadDashboard = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchDashboardSummary();
      setSummary(data);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.detail : "Failed to load dashboard metrics."
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDashboard();
  }, [loadDashboard]);

  const priorityData = normalizeBuckets(summary?.priority_distribution).map((item) => ({
    ...item,
    label: item.name.toUpperCase(),
  }));

  const categoryData = normalizeBuckets(summary?.category_distribution).map((item) => ({
    ...item,
    label: getCategoryLabel(item.name),
  }));

  const statusData = normalizeBuckets(summary?.status_distribution);

  const aiRatePct =
    summary !== null ? Math.round(summary.ai_assisted_resolution_rate) : 0;

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold text-slate-900">
            Operations Overview
          </h2>
          <p className="text-sm text-slate-500">
            {staff
              ? "Live telemetry across all enterprise incident queues, approvals, and AI resolutions."
              : "Live overview of your submitted IT support requests and AI investigation progress."}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={() => void loadDashboard()} disabled={loading}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </Button>
          <Button size="sm" onClick={() => onNavigate("/tickets")}>
            View All Tickets
          </Button>
        </div>
      </div>

      {error && (
        <div className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </div>
      )}

      {/* KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-7 gap-3.5">
        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-xs font-medium text-slate-500">
              <span>Total Tickets</span>
              <TicketIcon className="h-4 w-4 text-slate-400" />
            </div>
            <div className="mt-2 text-2xl font-bold text-slate-900 tabular-nums">
              {summary?.total_tickets ?? "—"}
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-xs font-medium text-slate-500">
              <span>Open Tickets</span>
              <FolderOpen className="h-4 w-4 text-[#1D3557]" />
            </div>
            <div className="mt-2 text-2xl font-semibold text-[#1D3557] tabular-nums">
              {summary?.open_tickets ?? "—"}
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-xs font-medium text-slate-500">
              <span>Resolved</span>
              <CheckCircle2 className="h-4 w-4 text-emerald-500" />
            </div>
            <div className="mt-2 text-2xl font-bold text-emerald-700 tabular-nums">
              {summary?.resolved_tickets ?? "—"}
            </div>
          </CardContent>
        </Card>

        <Card
          className={
            staff && (summary?.pending_approvals ?? 0) > 0
              ? "cursor-pointer border-amber-300 bg-amber-50/40 hover:bg-amber-50 transition-colors"
              : undefined
          }
          onClick={() => {
            if (staff) onNavigate("/approvals");
          }}
        >
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-xs font-medium text-slate-600">
              <span>Pending Approvals</span>
              <ShieldAlert className="h-4 w-4 text-amber-600" />
            </div>
            <div className="mt-2 text-2xl font-bold text-amber-700 tabular-nums">
              {summary?.pending_approvals ?? "—"}
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-xs font-medium text-slate-500">
              <span>Critical (P1)</span>
              <AlertTriangle className="h-4 w-4 text-red-500" />
            </div>
            <div className="mt-2 text-2xl font-bold text-red-600 tabular-nums">
              {summary?.critical_incidents ?? "—"}
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-xs font-medium text-slate-500">
              <span>Avg Resolution</span>
              <Clock className="h-4 w-4 text-slate-400" />
            </div>
            <div className="mt-2 text-2xl font-bold text-slate-900 tabular-nums">
              {formatMinutes(summary?.avg_resolution_minutes)}
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-xs font-medium text-slate-500">
              <span>AI Resolution Rate</span>
              <Bot className="h-4 w-4 text-[#111111]" />
            </div>
            <div className="mt-2 text-2xl font-semibold text-[#111111] tabular-nums">
              {summary ? `${aiRatePct}%` : "—"}
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Status Distribution Strip */}
      {statusData.length > 0 && (
        <Card>
          <CardContent className="p-4 flex flex-wrap items-center gap-3">
            <span className="text-xs font-semibold uppercase tracking-wider text-slate-500 mr-2">
              Queue Status Breakdown:
            </span>
            {statusData.map((s) => (
              <div
                key={s.name}
                className="flex items-center gap-2 rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs"
              >
                <StatusBadge status={s.name} />
                <span className="font-semibold text-slate-800 tabular-nums">
                  {s.count}
                </span>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      {/* Charts */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <Card>
          <CardHeader>
            <CardTitle>Ticket Priority Distribution</CardTitle>
            <CardDescription>
              Volume breakdown across P1 (Critical) through P4 (Low) severity tiers.
            </CardDescription>
          </CardHeader>
          <CardContent className="h-72">
            {priorityData.length === 0 ? (
              <div className="flex h-full items-center justify-center text-sm text-slate-400">
                No priority distribution data available.
              </div>
            ) : (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={priorityData}
                  margin={{ top: 10, right: 16, left: -16, bottom: 0 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#ECEBE8" />
                  <XAxis dataKey="label" tick={{ fontSize: 12, fill: "#666661" }} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 12, fill: "#666661" }} />
                  <Tooltip
                    contentStyle={{
                      borderRadius: "10px",
                      borderColor: "#E2E0DA",
                      fontSize: "12px",
                    }}
                  />
                  <Bar dataKey="count" name="Tickets" radius={[6, 6, 0, 0]}>
                    {priorityData.map((entry) => (
                      <Cell
                        key={entry.label}
                        fill={PRIORITY_COLORS[entry.label] ?? "#111111"}
                      />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Ticket Category Distribution</CardTitle>
            <CardDescription>
              Incident classification breakdown across enterprise IT domains.
            </CardDescription>
          </CardHeader>
          <CardContent className="h-72 flex flex-col sm:flex-row items-center gap-4">
            {categoryData.length === 0 ? (
              <div className="flex h-full w-full items-center justify-center text-sm text-slate-400">
                No category distribution data available.
              </div>
            ) : (
              <>
                <div className="h-56 w-full sm:w-1/2">
                  <ResponsiveContainer width="100%" height="100%">
                    <PieChart>
                      <Pie
                        data={categoryData}
                        dataKey="count"
                        nameKey="label"
                        cx="50%"
                        cy="50%"
                        innerRadius={50}
                        outerRadius={82}
                        paddingAngle={2}
                      >
                        {categoryData.map((entry, idx) => (
                          <Cell
                            key={entry.name}
                            fill={CATEGORY_COLORS[idx % CATEGORY_COLORS.length]}
                          />
                        ))}
                      </Pie>
                      <Tooltip
                        contentStyle={{
                          borderRadius: "10px",
                          borderColor: "#E2E0DA",
                          fontSize: "12px",
                        }}
                      />
                    </PieChart>
                  </ResponsiveContainer>
                </div>
                <div className="w-full sm:w-1/2 space-y-1.5 overflow-y-auto max-h-56 pr-1">
                  {categoryData.map((entry, idx) => (
                    <div
                      key={entry.name}
                      className="flex items-center justify-between text-xs py-1 border-b border-slate-100 last:border-0"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <span
                          className="h-2.5 w-2.5 rounded-full shrink-0"
                          style={{
                            backgroundColor:
                              CATEGORY_COLORS[idx % CATEGORY_COLORS.length],
                          }}
                        />
                        <span className="truncate text-slate-700">{entry.label}</span>
                      </div>
                      <span className="font-semibold text-slate-900 tabular-nums ml-2">
                        {entry.count}
                      </span>
                    </div>
                  ))}
                </div>
              </>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Recent Incidents */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0">
          <div>
            <CardTitle>Recent Incidents</CardTitle>
            <CardDescription>
              Click any incident row to open the 15-stage AI Investigation Workspace.
            </CardDescription>
          </div>
          <Button variant="outline" size="sm" onClick={() => onNavigate("/tickets")}>
            Open Queue
          </Button>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Ticket ID</TableHead>
                <TableHead>Subject</TableHead>
                <TableHead>Category</TableHead>
                <TableHead>Priority</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Updated</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {!summary || summary.recent_incidents.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={6} className="text-center py-8 text-slate-400">
                    {loading ? "Loading recent incidents..." : "No incidents recorded yet."}
                  </TableCell>
                </TableRow>
              ) : (
                summary.recent_incidents.map((ticket) => (
                  <TableRow
                    key={ticket.id}
                    className="cursor-pointer"
                    onClick={() => onNavigate(`/tickets/${ticket.id}`)}
                  >
                    <TableCell className="font-mono text-xs font-semibold text-[#111111] whitespace-nowrap">
                      {ticket.ticket_number}
                    </TableCell>
                    <TableCell className="max-w-md">
                      <div className="font-medium text-slate-900 truncate">
                        {ticket.subject}
                      </div>
                      {ticket.affected_system && (
                        <div className="text-xs text-slate-500 font-mono">
                          {ticket.affected_system}
                        </div>
                      )}
                    </TableCell>
                    <TableCell className="text-xs text-slate-600">
                      {getCategoryLabel(ticket.category)}
                    </TableCell>
                    <TableCell>
                      <PriorityBadge priority={ticket.priority} />
                    </TableCell>
                    <TableCell>
                      <StatusBadge status={ticket.status} />
                    </TableCell>
                    <TableCell className="text-xs text-slate-500 whitespace-nowrap">
                      {formatDateTime(ticket.updated_at || ticket.created_at)}
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}
