import React, { useCallback, useEffect, useState } from "react";
import {
  ArrowUpDown,
  Paperclip,
  Plus,
  RefreshCw,
  Search,
} from "lucide-react";
import { PriorityBadge, StatusBadge } from "@/components/StatusBadges";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input, Textarea } from "@/components/ui/input";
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
import {
  ApiError,
  createTicket,
  listTickets,
  uploadAttachment,
} from "@/lib/api";
import {
  AFFECTED_SYSTEMS,
  getCategoryLabel,
  TICKET_CATEGORIES,
  TICKET_PRIORITIES,
  TICKET_STATUSES,
} from "@/lib/constants";
import { formatDateTime } from "@/lib/utils";
import type { TicketSummary, TicketUrgency } from "@/types/api";

interface TicketsPageProps {
  onNavigate: (path: string) => void;
}

export function TicketsPage({ onNavigate }: TicketsPageProps) {
  const [tickets, setTickets] = useState<TicketSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Filters & sorting
  const [search, setSearch] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("all");
  const [priorityFilter, setPriorityFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all");
  const [sortBy, setSortBy] = useState<"created_at" | "priority" | "status">("created_at");
  const [sortDir, setSortDir] = useState<"desc" | "asc">("desc");

  // Create modal state
  const [createOpen, setCreateOpen] = useState(false);
  const [subject, setSubject] = useState("");
  const [category, setCategory] = useState("network");
  const [systemSelection, setSystemSelection] = useState("app-api-01");
  const [customSystem, setCustomSystem] = useState("");
  const [urgency, setUrgency] = useState<TicketUrgency>("medium");
  const [description, setDescription] = useState("");
  const [attachmentFile, setAttachmentFile] = useState<File | null>(null);
  const [autoInvestigate, setAutoInvestigate] = useState(true);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  const loadTickets = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await listTickets({
        search,
        category: categoryFilter,
        priority: priorityFilter,
        status: statusFilter,
        sort_by: sortBy,
        sort_dir: sortDir,
      });
      setTickets(res.items);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to load tickets.");
    } finally {
      setLoading(false);
    }
  }, [search, categoryFilter, priorityFilter, statusFilter, sortBy, sortDir]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadTickets();
    }, 180);
    return () => window.clearTimeout(timer);
  }, [loadTickets]);

  const resetCreateForm = () => {
    setSubject("");
    setCategory("network");
    setSystemSelection("app-api-01");
    setCustomSystem("");
    setUrgency("medium");
    setDescription("");
    setAttachmentFile(null);
    setAutoInvestigate(true);
    setCreateError(null);
  };

  const handleCreateSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreateError(null);
    const affectedSystem =
      systemSelection === "__custom__" ? customSystem.trim() : systemSelection;
    if (!affectedSystem) {
      setCreateError("Please specify an affected system or hostname.");
      return;
    }

    setCreating(true);
    try {
      const created = await createTicket({
        subject: subject.trim(),
        description: description.trim(),
        category,
        affected_system: affectedSystem,
        urgency,
        auto_investigate: autoInvestigate,
      });
      const createdId = "ticket" in created ? created.ticket.id : created.id;

      if (attachmentFile) {
        try {
          await uploadAttachment(createdId, attachmentFile);
        } catch (uploadErr) {
          setCreateError(
            uploadErr instanceof ApiError
              ? `Ticket created, but attachment upload failed: ${uploadErr.detail}`
              : "Ticket created, but attachment upload failed."
          );
          await loadTickets();
          setCreating(false);
          return;
        }
      }

      setCreateOpen(false);
      resetCreateForm();
      await loadTickets();
      onNavigate(`/tickets/${createdId}`);
    } catch (err) {
      setCreateError(
        err instanceof ApiError ? err.detail : "Failed to create support ticket."
      );
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold text-slate-900">
            Incidents &amp; Support Tickets
          </h2>
          <p className="text-sm text-slate-500">
            Submit IT incidents, trigger autonomous LangGraph investigations, and track resolutions.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={() => void loadTickets()} disabled={loading}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </Button>
          <Button
            size="sm"
            onClick={() => {
              resetCreateForm();
              setCreateOpen(true);
            }}
          >
            <Plus className="h-4 w-4" />
            New Incident Ticket
          </Button>
        </div>
      </div>

      {/* Filters Bar */}
      <Card>
        <CardContent className="p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-3">
          <div className="lg:col-span-2 relative">
            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-slate-400" />
            <Input
              placeholder="Search ticket ID, subject, system..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="pl-9"
            />
          </div>

          <Select value={categoryFilter} onValueChange={setCategoryFilter}>
            <SelectTrigger aria-label="Filter by category">
              <SelectValue placeholder="All Categories" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Categories</SelectItem>
              {TICKET_CATEGORIES.map((c) => (
                <SelectItem key={c.value} value={c.value}>
                  {c.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          <Select value={priorityFilter} onValueChange={setPriorityFilter}>
            <SelectTrigger aria-label="Filter by priority">
              <SelectValue placeholder="All Priorities" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Priorities</SelectItem>
              {TICKET_PRIORITIES.map((p) => (
                <SelectItem key={p} value={p}>
                  {p}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          <Select value={statusFilter} onValueChange={setStatusFilter}>
            <SelectTrigger aria-label="Filter by status">
              <SelectValue placeholder="All Statuses" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Statuses</SelectItem>
              {TICKET_STATUSES.map((s) => (
                <SelectItem key={s} value={s}>
                  {s.replace(/_/g, " ")}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          <div className="flex items-center gap-1.5 min-w-[148px]">
            <Select
              value={sortBy}
              onValueChange={(v) =>
                setSortBy(v as "created_at" | "priority" | "status")
              }
            >
              <SelectTrigger aria-label="Sort by field" className="min-w-[116px]">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="created_at">Created</SelectItem>
                <SelectItem value="priority">Priority</SelectItem>
                <SelectItem value="status">Status</SelectItem>
              </SelectContent>
            </Select>
            <Button
              type="button"
              variant="outline"
              size="icon"
              onClick={() => setSortDir((d) => (d === "desc" ? "asc" : "desc"))}
              title={`Direction: ${sortDir.toUpperCase()}`}
              aria-label="Toggle sort direction"
            >
              <ArrowUpDown className="h-4 w-4" />
            </Button>
          </div>
        </CardContent>
      </Card>

      {error && (
        <div className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </div>
      )}

      {/* Tickets Table */}
      <Card>
        <CardContent className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Ticket ID</TableHead>
                <TableHead>Subject</TableHead>
                <TableHead>Category</TableHead>
                <TableHead>Priority</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Created Date</TableHead>
                <TableHead>Handler</TableHead>
                <TableHead>AI Investigation</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {tickets.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={8} className="py-10 text-center text-slate-400">
                    {loading
                      ? "Loading incidents..."
                      : "No tickets match the current filters."}
                  </TableCell>
                </TableRow>
              ) : (
                tickets.map((t) => (
                  <TableRow
                    key={t.id}
                    className="cursor-pointer"
                    onClick={() => onNavigate(`/tickets/${t.id}`)}
                  >
                    <TableCell className="font-mono text-xs font-semibold text-[#111111] whitespace-nowrap">
                      {t.ticket_number}
                    </TableCell>
                    <TableCell className="max-w-sm">
                      <div className="font-medium text-slate-900 truncate">
                        {t.subject}
                      </div>
                      {t.affected_system && (
                        <div className="text-xs font-mono text-slate-500 truncate">
                          {t.affected_system}
                        </div>
                      )}
                    </TableCell>
                    <TableCell className="text-xs text-slate-600 whitespace-nowrap">
                      {getCategoryLabel(t.category)}
                    </TableCell>
                    <TableCell>
                      <PriorityBadge priority={t.priority} />
                    </TableCell>
                    <TableCell>
                      <StatusBadge status={t.status} />
                    </TableCell>
                    <TableCell className="text-xs text-slate-500 whitespace-nowrap">
                      {formatDateTime(t.created_at)}
                    </TableCell>
                    <TableCell className="text-xs text-slate-600 whitespace-nowrap">
                      {t.assigned_to_name || t.assigned_to_email || "Unassigned"}
                    </TableCell>
                    <TableCell>
                      {t.ai_investigation_status || t.latest_workflow_status ? (
                        <StatusBadge
                          status={t.ai_investigation_status || t.latest_workflow_status}
                        />
                      ) : (
                        <span className="text-xs text-slate-400">Not run</span>
                      )}
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      {/* Create Ticket Dialog */}
      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>Create Support Incident Ticket</DialogTitle>
            <DialogDescription>
              Describe the technical issue. The AI agent will automatically run
              prompt-injection screening, triage, and read-only diagnostics.
            </DialogDescription>
          </DialogHeader>

          <form onSubmit={handleCreateSubmit} className="space-y-4">
            {createError && (
              <div className="rounded-md border border-red-200 bg-red-50 p-3 text-xs text-red-800">
                {createError}
              </div>
            )}

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-slate-700" htmlFor="ticket-subject">
                Subject
              </label>
              <Input
                id="ticket-subject"
                required
                placeholder="e.g., API gateway returning 502 errors on app-api-01"
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-700" htmlFor="ticket-category">
                  Category
                </label>
                <Select value={category} onValueChange={setCategory}>
                  <SelectTrigger id="ticket-category" aria-label="Category">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {TICKET_CATEGORIES.map((c) => (
                      <SelectItem key={c.value} value={c.value}>
                        {c.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-700" htmlFor="ticket-urgency">
                  Urgency
                </label>
                <Select
                  value={urgency}
                  onValueChange={(v) => setUrgency(v as TicketUrgency)}
                >
                  <SelectTrigger id="ticket-urgency" aria-label="Urgency">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="low">Low — Minimal impact</SelectItem>
                    <SelectItem value="medium">Medium — Standard disruption</SelectItem>
                    <SelectItem value="high">High — Degraded service</SelectItem>
                    <SelectItem value="critical">Critical — Production outage</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-700" htmlFor="ticket-system">
                  Affected System
                </label>
                <Select value={systemSelection} onValueChange={setSystemSelection}>
                  <SelectTrigger id="ticket-system" aria-label="Affected System">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {AFFECTED_SYSTEMS.map((sys) => (
                      <SelectItem key={sys.value} value={sys.value}>
                        {sys.label}
                      </SelectItem>
                    ))}
                    <SelectItem value="__custom__">Custom Hostname / System</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              {systemSelection === "__custom__" && (
                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-slate-700" htmlFor="custom-sys">
                    Custom Host / Asset
                  </label>
                  <Input
                    id="custom-sys"
                    required
                    placeholder="e.g., cache02.prod"
                    value={customSystem}
                    onChange={(e) => setCustomSystem(e.target.value)}
                  />
                </div>
              )}
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-slate-700" htmlFor="ticket-desc">
                Detailed Problem Description
              </label>
              <Textarea
                id="ticket-desc"
                required
                rows={4}
                placeholder="Include observed symptoms, error codes, affected users, and timestamps..."
                value={description}
                onChange={(e) => setDescription(e.target.value)}
              />
            </div>

            <div className="space-y-1.5">
              <label
                className="text-xs font-medium text-slate-700 flex items-center gap-1.5"
                htmlFor="ticket-attachment"
              >
                <Paperclip className="h-3.5 w-3.5 text-slate-500" />
                Optional File Attachment (.txt, .log, .json, .csv, .md, .png, .jpg, .pdf)
              </label>
              <Input
                id="ticket-attachment"
                type="file"
                accept=".txt,.log,.json,.csv,.md,.png,.jpg,.pdf"
                onChange={(e) => setAttachmentFile(e.target.files?.[0] ?? null)}
              />
            </div>

            <label className="flex items-center gap-2 text-xs text-slate-700 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={autoInvestigate}
                onChange={(e) => setAutoInvestigate(e.target.checked)}
                className="rounded border-black/20 text-[#111111] focus:ring-[#111111]"
              />
              Run 15-stage AI triage and initial diagnostic investigation immediately on submit
            </label>

            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => setCreateOpen(false)}
                disabled={creating}
              >
                Cancel
              </Button>
              <Button type="submit" disabled={creating}>
                {creating ? "Submitting & Investigating..." : "Submit Incident Ticket"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
