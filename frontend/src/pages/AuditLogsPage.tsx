import React, { useCallback, useEffect, useState } from "react";
import { ChevronDown, ChevronRight, RefreshCw, Search } from "lucide-react";
import { StatusBadge } from "@/components/StatusBadges";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { ApiError, listAuditLogs } from "@/lib/api";
import { formatDateTime } from "@/lib/utils";
import type { AuditLogItem } from "@/types/api";

const COMMON_EVENT_TYPES = [
  "admin.user_role_updated",
  "approval.decision_denied",
  "approval.executed",
  "approval.expired",
  "approval.expired_blocked",
  "approval.modification_requested",
  "approval.replay_blocked",
  "approval.requested",
  "approval.tamper_blocked",
  "approval.unauthorized_decider_blocked",
  "auth.login",
  "auth.login_failed",
  "auth.register",
  "chat.access_denied",
  "chat.prompt_injection_detected",
  "chat.query",
  "policy.evaluated",
  "policy.update_denied",
  "policy.updated",
  "security.prompt_injection_detected",
  "ticket.access_denied",
  "ticket.attachment_uploaded",
  "ticket.created",
  "ticket.investigation_triggered",
  "ticket.message_added",
  "ticket.reopened",
  "ticket.resolution_confirmed",
  "ticket.resolution_rejected",
  "ticket.resolved",
  "tool.diagnostic_blocked",
  "tool.diagnostic_executed",
  "tool.remediation_blocked",
  "tool.remediation_executed",
  "workflow.completed",
  "workflow.intake",
  "workflow.paused_for_approval",
];

export function AuditLogsPage() {
  const [logs, setLogs] = useState<AuditLogItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [ticketFilter, setTicketFilter] = useState("");
  const [eventFilter, setEventFilter] = useState("all");
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({});

  const loadLogs = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await listAuditLogs({
        ticket_id: ticketFilter,
        event_type: eventFilter,
        limit: 200,
      });
      setLogs(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.detail : "Failed to load audit logs."
      );
    } finally {
      setLoading(false);
    }
  }, [ticketFilter, eventFilter]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadLogs();
    }, 180);
    return () => window.clearTimeout(timer);
  }, [loadLogs]);

  const toggleRow = (id: string) => {
    setExpandedIds((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold text-slate-900">
            Immutable Security &amp; Operations Audit Trail
          </h2>
          <p className="text-sm text-slate-500">
            Chronological record of authentication, RBAC denials, approvals, tool executions, and policy changes ({total} matching events).
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void loadLogs()}
          disabled={loading}
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </Button>
      </div>

      {/* Filters */}
      <Card>
        <CardContent className="p-4 grid grid-cols-1 sm:grid-cols-3 gap-3">
          <div className="relative">
            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-slate-400" />
            <Input
              placeholder="Filter by ticket ID or INC-2026-..."
              value={ticketFilter}
              onChange={(e) => setTicketFilter(e.target.value)}
              className="pl-9"
            />
          </div>

          <Select value={eventFilter} onValueChange={setEventFilter}>
            <SelectTrigger aria-label="Filter by event type">
              <SelectValue placeholder="All Event Types" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Event Types</SelectItem>
              {COMMON_EVENT_TYPES.map((ev) => (
                <SelectItem key={ev} value={ev}>
                  {ev}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          <div className="flex items-center justify-end text-xs text-slate-500">
            Click any row to inspect JSON event payload
          </div>
        </CardContent>
      </Card>

      {error && (
        <div className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </div>
      )}

      <Card>
        <CardContent className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-7 px-2" />
                <TableHead className="px-2">Timestamp</TableHead>
                <TableHead className="px-2">Event Type</TableHead>
                <TableHead className="px-2">Actor</TableHead>
                <TableHead className="px-2">Resource</TableHead>
                <TableHead className="px-2">Action</TableHead>
                <TableHead className="px-2">Outcome</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {logs.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={7} className="py-10 text-center text-slate-400">
                    {loading ? "Loading audit logs..." : "No audit log entries match filters."}
                  </TableCell>
                </TableRow>
              ) : (
                logs.map((entry) => {
                  const expanded = Boolean(expandedIds[entry.id]);
                  return (
                    <React.Fragment key={entry.id}>
                      <TableRow
                        className="cursor-pointer"
                        onClick={() => toggleRow(entry.id)}
                      >
                        <TableCell className="px-2">
                          {expanded ? (
                            <ChevronDown className="h-4 w-4 text-slate-500" />
                          ) : (
                            <ChevronRight className="h-4 w-4 text-slate-500" />
                          )}
                        </TableCell>
                        <TableCell className="px-2 text-[11px] text-slate-500 whitespace-nowrap">
                          {formatDateTime(entry.created_at)}
                        </TableCell>
                        <TableCell className="px-2 font-mono text-[11px] font-semibold text-slate-900 break-all max-w-[200px]">
                          {entry.event_type}
                        </TableCell>
                        <TableCell className="px-2 text-xs max-w-[170px]">
                          <div className="font-medium text-slate-800 truncate">
                            {entry.actor_email || "system"}
                          </div>
                          {entry.actor_role && (
                            <div className="text-[11px] text-slate-500 truncate">
                              {entry.actor_role}
                            </div>
                          )}
                        </TableCell>
                        <TableCell className="px-2 text-[11px] font-mono text-slate-600 max-w-[140px] truncate">
                          {entry.resource_type}
                          {entry.resource_id ? `:${entry.resource_id.slice(0, 8)}` : ""}
                        </TableCell>
                        <TableCell className="px-2">
                          <Badge variant="outline" className="font-mono text-[10px]">
                            {entry.action}
                          </Badge>
                        </TableCell>
                        <TableCell className="px-2">
                          <StatusBadge status={entry.outcome} />
                        </TableCell>
                      </TableRow>
                      {expanded && (
                        <TableRow className="bg-slate-50/90 hover:bg-slate-50/90">
                          <TableCell colSpan={7} className="p-4">
                            <div className="flex flex-wrap gap-4 text-xs text-slate-600 mb-2">
                              {entry.ticket_id && (
                                <span>
                                  <strong>Ticket ID:</strong>{" "}
                                  <code className="font-mono">{entry.ticket_id}</code>
                                </span>
                              )}
                              {entry.resource_id && (
                                <span>
                                  <strong>Resource ID:</strong>{" "}
                                  <code className="font-mono">{entry.resource_id}</code>
                                </span>
                              )}
                              {entry.ip_address && (
                                <span>
                                  <strong>Source IP:</strong>{" "}
                                  <code className="font-mono">{entry.ip_address}</code>
                                </span>
                              )}
                            </div>
                            <pre className="rounded-xl bg-[#141413] text-[#F8F7F5] p-3.5 text-xs font-mono overflow-x-auto max-h-64">
                              {JSON.stringify(entry.details_json, null, 2)}
                            </pre>
                          </TableCell>
                        </TableRow>
                      )}
                    </React.Fragment>
                  );
                })
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}
