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
  "ticket.created",
  "ticket.investigated",
  "ticket.resolved",
  "ticket.reopened",
  "approval.requested",
  "approval.decided",
  "approval.executed",
  "tool.executed",
  "policy.updated",
  "user.role_updated",
  "auth.login",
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
                <TableHead className="w-8" />
                <TableHead>Timestamp</TableHead>
                <TableHead>Event Type</TableHead>
                <TableHead>Actor</TableHead>
                <TableHead>Resource</TableHead>
                <TableHead>Action</TableHead>
                <TableHead>Outcome</TableHead>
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
                        <TableCell>
                          {expanded ? (
                            <ChevronDown className="h-4 w-4 text-slate-500" />
                          ) : (
                            <ChevronRight className="h-4 w-4 text-slate-500" />
                          )}
                        </TableCell>
                        <TableCell className="text-xs text-slate-500 whitespace-nowrap">
                          {formatDateTime(entry.created_at)}
                        </TableCell>
                        <TableCell className="font-mono text-xs font-semibold text-slate-900">
                          {entry.event_type}
                        </TableCell>
                        <TableCell className="text-xs">
                          <div className="font-medium text-slate-800">
                            {entry.actor_email || "system"}
                          </div>
                          {entry.actor_role && (
                            <div className="text-[11px] text-slate-500">
                              {entry.actor_role}
                            </div>
                          )}
                        </TableCell>
                        <TableCell className="text-xs font-mono text-slate-600">
                          {entry.resource_type}
                          {entry.resource_id ? `:${entry.resource_id.slice(0, 8)}` : ""}
                        </TableCell>
                        <TableCell>
                          <Badge variant="outline" className="font-mono text-[11px]">
                            {entry.action}
                          </Badge>
                        </TableCell>
                        <TableCell>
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
                            <pre className="rounded-md bg-slate-900 text-slate-100 p-3 text-xs font-mono overflow-x-auto max-h-64">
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
