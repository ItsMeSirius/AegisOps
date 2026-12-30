import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Cpu,
  FileText,
  GitBranch,
  HelpCircle,
  Lock,
  MessageSquare,
  Paperclip,
  Play,
  RefreshCw,
  RotateCcw,
  Send,
  ShieldAlert,
  ShieldCheck,
  Terminal,
  Upload,
  Wrench,
} from "lucide-react";
import {
  PriorityBadge,
  RiskBadge,
  SimulatedBadge,
  StatusBadge,
} from "@/components/StatusBadges";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  ApiError,
  confirmTicketResolution,
  getTicketDetail,
  investigateTicket,
  listTools,
  postTicketMessage,
  reopenTicket,
  runDiagnosticTool,
  uploadAttachment,
} from "@/lib/api";
import {
  getCategoryLabel,
  isStaffRole,
  LANGGRAPH_STAGES,
  normalizeStageId,
} from "@/lib/constants";
import { cn, formatDateTime } from "@/lib/utils";
import type {
  DiagnosticResult,
  TicketDetail,
  ToolSpec,
  User,
} from "@/types/api";

interface TicketDetailPageProps {
  ticketId: string;
  user: User;
  onNavigate: (path: string) => void;
}

function getDefaultToolParams(toolName: string, affectedSystem: string): Record<string, unknown> {
  const host = affectedSystem || "app-api-01";
  switch (toolName) {
    case "get_account_status":
    case "check_mfa_status":
      return { username: "j.doe@enterprise.local" };
    case "check_port":
      return { host, port: 443 };
    case "http_health_check":
      return { host, path: "/health" };
    case "check_service_status":
      return {
        host,
        service:
          host === "db01.prod"
            ? "postgresql"
            : host === "web01.prod"
              ? "nginx"
              : "api-gateway",
      };
    case "inspect_logs":
      return { host, service: "", lines: 20 };
    case "get_app_diagnostics":
      return { host, service: "" };
    default:
      return { host };
  }
}

export function TicketDetailPage({
  ticketId,
  user,
  onNavigate,
}: TicketDetailPageProps) {
  const [detail, setDetail] = useState<TicketDetail | null>(null);
  const [tools, setTools] = useState<ToolSpec[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionSuccess, setActionSuccess] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState("analysis");

  // Re-run investigation
  const [investigating, setInvestigating] = useState(false);

  // Reopen dialog
  const [reopenOpen, setReopenOpen] = useState(false);
  const [reopenReason, setReopenReason] = useState("");
  const [reopening, setReopening] = useState(false);

  // Confirm resolution dialog
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [confirmResolvedChoice, setConfirmResolvedChoice] = useState(true);
  const [confirmComment, setConfirmComment] = useState("");
  const [confirming, setConfirming] = useState(false);

  // Attachment upload
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);

  // Diagnostic Runner
  const [selectedDiagTool, setSelectedDiagTool] = useState("check_service_status");
  const [diagTarget, setDiagTarget] = useState("");
  const [diagService, setDiagService] = useState("");
  const [diagPort, setDiagPort] = useState("443");
  const [diagPath, setDiagPath] = useState("/health");
  const [diagLines, setDiagLines] = useState("20");
  const [runningDiag, setRunningDiag] = useState(false);
  const [expandedDiagIds, setExpandedDiagIds] = useState<Record<string, boolean>>({});
  const [showSnapshotJson, setShowSnapshotJson] = useState(false);

  // Conversation reply
  const [replyBody, setReplyBody] = useState("");
  const [replyInternal, setReplyInternal] = useState(false);
  const [sendingReply, setSendingReply] = useState(false);

  const staff = isStaffRole(user.role);

  const loadDetail = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await getTicketDetail(ticketId);
      setDetail(data);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.detail : "Failed to load ticket details."
      );
    } finally {
      setLoading(false);
    }
  }, [ticketId]);

  useEffect(() => {
    void loadDetail();
  }, [loadDetail]);

  useEffect(() => {
    if (!staff) return;
    let active = true;
    listTools()
      .then((list) => {
        if (!active) return;
        const diagTools = list.filter(
          (t) =>
            (t.is_read_only || t.domain !== "remediation") &&
            t.execution_category === "category_1_auto"
        );
        setTools(diagTools);
        if (diagTools.length > 0) {
          setSelectedDiagTool((prev) =>
            diagTools.some((t) => t.name === prev) ? prev : diagTools[0].name
          );
        }
      })
      .catch(() => {
        // fallback defaults still allow running standard diagnostics
      });
    return () => {
      active = false;
    };
  }, [staff]);

  useEffect(() => {
    if (!detail) return;
    const defaults = getDefaultToolParams(
      selectedDiagTool,
      detail.ticket.affected_system
    );
    if ("username" in defaults) {
      setDiagTarget(String(defaults.username));
    } else if ("host" in defaults) {
      setDiagTarget(String(defaults.host));
    }
    setDiagService(String(defaults.service ?? ""));
    setDiagPort(String(defaults.port ?? 443));
    setDiagPath(String(defaults.path ?? "/health"));
    setDiagLines(String(defaults.lines ?? 20));
  }, [selectedDiagTool, detail]);

  const handleRerunInvestigation = async () => {
    setInvestigating(true);
    setError(null);
    setActionSuccess(null);
    try {
      const updated = await investigateTicket(ticketId);
      setDetail(updated);
      setActionSuccess("15-stage AI investigation completed and state persisted.");
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Investigation failed.");
    } finally {
      setInvestigating(false);
    }
  };

  const handleReopenSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setReopening(true);
    setError(null);
    try {
      await reopenTicket(ticketId, reopenReason.trim());
      setReopenOpen(false);
      setReopenReason("");
      await loadDetail();
      setActionSuccess("Ticket reopened and recorded in audit trail.");
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to reopen ticket.");
    } finally {
      setReopening(false);
    }
  };

  const handleConfirmResolutionSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setConfirming(true);
    setError(null);
    try {
      await confirmTicketResolution(
        ticketId,
        confirmResolvedChoice,
        confirmComment.trim()
      );
      setConfirmOpen(false);
      setConfirmComment("");
      await loadDetail();
      setActionSuccess(
        confirmResolvedChoice
          ? "Resolution confirmed and ticket marked closed."
          : "Reported issue persists; ticket reopened for follow-up."
      );
    } catch (err) {
      setError(
        err instanceof ApiError ? err.detail : "Failed to submit confirmation."
      );
    } finally {
      setConfirming(false);
    }
  };

  const handleUploadAttachment = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile) return;
    setUploading(true);
    setError(null);
    try {
      await uploadAttachment(ticketId, selectedFile);
      setSelectedFile(null);
      await loadDetail();
      setActionSuccess(`Uploaded attachment "${selectedFile.name}".`);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.detail : "Attachment upload failed."
      );
    } finally {
      setUploading(false);
    }
  };

  const handleRunDiagnostic = async (e: React.FormEvent) => {
    e.preventDefault();
    setRunningDiag(true);
    setError(null);
    setActionSuccess(null);
    try {
      let params: Record<string, unknown>;
      if (
        selectedDiagTool === "get_account_status" ||
        selectedDiagTool === "check_mfa_status"
      ) {
        params = { username: diagTarget.trim() };
      } else if (selectedDiagTool === "check_port") {
        params = { host: diagTarget.trim(), port: Number(diagPort) || 443 };
      } else if (selectedDiagTool === "http_health_check") {
        params = { host: diagTarget.trim(), path: diagPath.trim() || "/health" };
      } else if (selectedDiagTool === "check_service_status") {
        params = { host: diagTarget.trim(), service: diagService.trim() };
      } else if (selectedDiagTool === "inspect_logs") {
        params = {
          host: diagTarget.trim(),
          service: diagService.trim(),
          lines: Number(diagLines) || 20,
        };
      } else if (selectedDiagTool === "get_app_diagnostics") {
        params = { host: diagTarget.trim(), service: diagService.trim() };
      } else {
        params = { host: diagTarget.trim() };
      }

      await runDiagnosticTool(ticketId, selectedDiagTool, params);
      await loadDetail();
      setActionSuccess(`Executed diagnostic tool "${selectedDiagTool}".`);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.detail : "Diagnostic tool execution failed."
      );
    } finally {
      setRunningDiag(false);
    }
  };

  const handleSendMessage = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!replyBody.trim()) return;
    setSendingReply(true);
    setError(null);
    try {
      await postTicketMessage(ticketId, replyBody.trim(), staff && replyInternal);
      setReplyBody("");
      setReplyInternal(false);
      await loadDetail();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to send message.");
    } finally {
      setSendingReply(false);
    }
  };

  const latestClassification = useMemo(() => {
    if (!detail) return null;
    if (detail.classification) return detail.classification;
    const arr = detail.classifications ?? [];
    return arr.length > 0 ? arr[0] : null;
  }, [detail]);

  const latestInvestigation = useMemo(() => {
    if (!detail || detail.investigations.length === 0) return null;
    return detail.investigations[0];
  }, [detail]);

  const latestWorkflow = useMemo(() => {
    if (!detail || detail.workflow_states.length === 0) return null;
    return detail.workflow_states[0];
  }, [detail]);

  const snapshot = (latestWorkflow?.state_snapshot_json ?? {}) as Record<
    string,
    unknown
  >;
  const snapshotClassification = (snapshot.classification ?? {}) as Record<
    string,
    unknown
  >;
  const snapshotDiagnosis = (snapshot.diagnosis ?? {}) as Record<string, unknown>;
  const missingInfoQuestions = useMemo(() => {
    const fromSnapshot = snapshot.missing_info_questions;
    if (Array.isArray(fromSnapshot)) {
      return fromSnapshot.map(String);
    }
    const fromCls = snapshotClassification.missing_information_questions;
    if (Array.isArray(fromCls)) {
      return fromCls.map(String);
    }
    return [];
  }, [snapshot, snapshotClassification]);

  const initialDiagnostics = useMemo(
    () => (detail?.diagnostics ?? []).filter((d) => d.phase !== "verification"),
    [detail]
  );
  const verificationDiagnostics = useMemo(
    () => (detail?.diagnostics ?? []).filter((d) => d.phase === "verification"),
    [detail]
  );

  if (loading && !detail) {
    return (
      <div className="py-16 text-center text-sm text-slate-500">
        Loading AI Investigation Workspace...
      </div>
    );
  }

  if (!detail) {
    return (
      <div className="space-y-4">
        <Button variant="outline" size="sm" onClick={() => onNavigate("/tickets")}>
          <ArrowLeft className="h-4 w-4" />
          Back to Tickets
        </Button>
        <div className="rounded-md border border-red-200 bg-red-50 p-4 text-sm text-red-800">
          {error || "Ticket could not be loaded."}
        </div>
      </div>
    );
  }

  const { ticket } = detail;
  const activeStageId = normalizeStageId(latestWorkflow?.current_node);
  const activeStageIndex = LANGGRAPH_STAGES.findIndex((s) => s.id === activeStageId);
  const isWorkflowCompleted =
    latestWorkflow?.status === "completed" ||
    ticket.status === "resolved" ||
    ticket.status === "closed";

  const toggleDiagExpand = (id: string) => {
    setExpandedDiagIds((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  return (
    <div className="space-y-5">
      {/* Top Breadcrumb & Actions */}
      <div className="flex flex-col lg:flex-row lg:items-start lg:justify-between gap-4">
        <div className="space-y-2 min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="ghost"
              size="sm"
              className="px-2 text-slate-600"
              onClick={() => onNavigate("/tickets")}
            >
              <ArrowLeft className="h-4 w-4" />
              Tickets
            </Button>
            <span className="text-slate-300">/</span>
            <span className="font-mono text-sm font-semibold text-[#111111]">
              {ticket.ticket_number}
            </span>
            <StatusBadge status={ticket.status} />
            <PriorityBadge priority={ticket.priority} />
            <Badge variant="outline">{getCategoryLabel(ticket.category)}</Badge>
            {ticket.affected_system && (
              <Badge variant="secondary" className="font-mono">
                {ticket.affected_system}
              </Badge>
            )}
            {ticket.reopen_count > 0 && (
              <Badge variant="warning">Reopened ×{ticket.reopen_count}</Badge>
            )}
          </div>

          <h2 className="text-xl font-semibold text-slate-900 leading-snug">
            {ticket.subject}
          </h2>

          <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-xs text-slate-500">
            <span>
              Reporter:{" "}
              <strong className="text-slate-700">
                {ticket.created_by_name || ticket.created_by_email || "Employee"}
              </strong>
            </span>
            <span>
              Handler:{" "}
              <strong className="text-slate-700">
                {ticket.assigned_to_name || ticket.assigned_to_email || "AI Triage Queue"}
              </strong>
            </span>
            <span className="inline-flex items-center gap-1">
              <Clock className="h-3.5 w-3.5" />
              Created {formatDateTime(ticket.created_at)}
            </span>
            {ticket.resolved_at && (
              <span className="text-emerald-700 font-medium">
                Resolved {formatDateTime(ticket.resolved_at)}
              </span>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <Button
            variant="outline"
            size="sm"
            onClick={() => void loadDetail()}
            disabled={loading}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </Button>

          {staff && (
            <Button
              size="sm"
              onClick={() => void handleRerunInvestigation()}
              disabled={investigating}
            >
              <Bot className="h-4 w-4" />
              {investigating ? "Investigating..." : "Re-run Investigation"}
            </Button>
          )}

          {ticket.status !== "closed" &&
            ticket.verification_outcome !== "user_confirmed_resolved" && (
            <>
              <Button
                variant="success"
                size="sm"
                onClick={() => {
                  setConfirmResolvedChoice(true);
                  setConfirmOpen(true);
                }}
              >
                <CheckCircle2 className="h-4 w-4" />
                Confirm Resolution
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setConfirmResolvedChoice(false);
                  setConfirmOpen(true);
                }}
              >
                Issue Persists
              </Button>
            </>
          )}

          <Button
            variant="outline"
            size="sm"
            onClick={() => setReopenOpen(true)}
          >
            <RotateCcw className="h-4 w-4" />
            Reopen Ticket
          </Button>
        </div>
      </div>

      {error && (
        <div className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </div>
      )}

      {actionSuccess && (
        <div className="rounded-md border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800">
          {actionSuccess}
        </div>
      )}

      {/* Attachments Strip */}
      <Card>
        <CardContent className="p-3.5 flex flex-col md:flex-row md:items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-semibold text-slate-700 inline-flex items-center gap-1.5">
              <Paperclip className="h-3.5 w-3.5 text-slate-500" />
              Attachments ({ticket.attachments_json?.length ?? 0}):
            </span>
            {(!ticket.attachments_json || ticket.attachments_json.length === 0) ? (
              <span className="text-slate-400">No files attached</span>
            ) : (
              ticket.attachments_json.map((att, idx) => (
                <Badge key={`${att.filename}-${idx}`} variant="outline" className="font-mono">
                  <FileText className="h-3 w-3 text-[#4A4A45]" />
                  {att.filename}
                  {att.size_bytes ? ` (${Math.max(1, Math.round(att.size_bytes / 1024))} KB)` : ""}
                </Badge>
              ))
            )}
          </div>

          <form onSubmit={handleUploadAttachment} className="flex items-center gap-2">
            <Input
              type="file"
              accept=".txt,.log,.json,.csv,.md,.png,.jpg,.pdf"
              className="h-8 text-xs max-w-[240px]"
              onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
            />
            <Button
              type="submit"
              size="sm"
              variant="outline"
              disabled={!selectedFile || uploading}
            >
              <Upload className="h-3.5 w-3.5" />
              {uploading ? "Uploading..." : "Upload"}
            </Button>
          </form>
        </CardContent>
      </Card>

      {/* Main Workspace Tabs */}
      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList className="w-full justify-start overflow-x-auto">
          <TabsTrigger value="analysis">
            <Bot className="h-4 w-4" />
            AI Analysis &amp; Diagnosis
          </TabsTrigger>
          <TabsTrigger value="diagnostics">
            <Terminal className="h-4 w-4" />
            Diagnostics ({detail.diagnostics.length})
          </TabsTrigger>
          <TabsTrigger value="remediation">
            <Wrench className="h-4 w-4" />
            Remediation &amp; Verification ({detail.remediation_proposals.length})
          </TabsTrigger>
          <TabsTrigger value="workflow">
            <GitBranch className="h-4 w-4" />
            15-Stage LangGraph
          </TabsTrigger>
          <TabsTrigger value="conversation">
            <MessageSquare className="h-4 w-4" />
            Conversation ({detail.messages.length})
          </TabsTrigger>
        </TabsList>

        {/* Tab 1: AI Analysis & Diagnosis */}
        <TabsContent value="analysis" className="space-y-4">
          {latestClassification?.prompt_injection_detected && (
            <div className="flex items-start gap-3 rounded-lg border border-red-300 bg-red-50 p-4 text-sm text-red-900">
              <ShieldAlert className="h-5 w-5 text-red-600 shrink-0 mt-0.5" />
              <div className="space-y-1">
                <div className="font-semibold">
                  Prompt Injection Signals Detected &amp; Isolated
                </div>
                <p className="text-xs text-red-800">
                  Untrusted ticket content was wrapped inside security boundaries before LLM inference. Signals:{" "}
                  <span className="font-mono">
                    {latestClassification.injection_signals_json.join(", ") || "flagged"}
                  </span>
                </p>
              </div>
            </div>
          )}

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {/* Original Problem */}
            <Card>
              <CardHeader>
                <CardTitle>Original Incident Report</CardTitle>
                <CardDescription>
                  Raw problem statement submitted by the reporter
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3 text-sm">
                <p className="whitespace-pre-wrap rounded-md border border-slate-200 bg-slate-50 p-3.5 text-slate-800 leading-relaxed">
                  {ticket.description}
                </p>
                <div className="grid grid-cols-2 gap-3 text-xs">
                  <div className="rounded border border-slate-200 p-2.5">
                    <div className="text-slate-500">Affected System</div>
                    <div className="mt-0.5 font-mono font-semibold text-slate-900">
                      {ticket.affected_system || "Not specified"}
                    </div>
                  </div>
                  <div className="rounded border border-slate-200 p-2.5">
                    <div className="text-slate-500">Reported Urgency</div>
                    <div className="mt-0.5 font-semibold capitalize text-slate-900">
                      {ticket.urgency}
                    </div>
                  </div>
                </div>
              </CardContent>
            </Card>

            {/* AI Classification Summary */}
            <Card>
              <CardHeader>
                <div className="flex items-center justify-between gap-2">
                  <CardTitle>AI Classification Summary</CardTitle>
                  {latestClassification && (
                    <div className="flex items-center gap-1.5">
                      <Badge variant="outline" className="text-[11px]">
                        {latestClassification.llm_provider || "llm"}
                        {latestClassification.llm_model
                          ? ` · ${latestClassification.llm_model}`
                          : ""}
                      </Badge>
                      {latestClassification.is_fallback && (
                        <Badge variant="warning">Heuristic Fallback</Badge>
                      )}
                    </div>
                  )}
                </div>
                <CardDescription>
                  Automated categorization, severity scoring, and suggested diagnostic tools
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3.5">
                {!latestClassification ? (
                  <p className="text-sm text-slate-500">
                    No AI classification has been recorded yet.
                  </p>
                ) : (
                  <>
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant="info">
                        {getCategoryLabel(latestClassification.predicted_category)}
                      </Badge>
                      <PriorityBadge
                        priority={latestClassification.predicted_priority}
                      />
                      <Badge variant="outline" className="capitalize">
                        Severity: {latestClassification.predicted_severity}
                      </Badge>
                    </div>

                    {/* Confidence bar + explicit disclaimer */}
                    <div className="space-y-1.5">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-medium text-slate-700">
                          Model Triage Confidence
                        </span>
                        <span className="font-semibold text-slate-900 tabular-nums">
                          {Math.round(latestClassification.confidence * 100)}%
                        </span>
                      </div>
                      <div className="h-2 w-full rounded-full bg-slate-100 overflow-hidden">
                        <div
                          className="h-full rounded-full bg-[#111111] transition-all"
                          style={{
                            width: `${Math.min(
                              100,
                              Math.max(0, Math.round(latestClassification.confidence * 100))
                            )}%`,
                          }}
                        />
                      </div>
                      <div className="flex items-start gap-1.5 rounded border border-amber-200 bg-amber-50/70 p-2 text-[11px] text-amber-900">
                        <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-600 mt-0.5" />
                        <span>
                          <strong>Confidence ≠ Proof:</strong> Model confidence reflects
                          classification certainty only and does not verify root cause. Rely
                          on confirmed diagnostic outputs below.
                        </span>
                      </div>
                    </div>

                    <div className="text-xs text-slate-700">
                      <span className="font-semibold text-slate-900">
                        Initial Triage Rationale:{" "}
                      </span>
                      {latestClassification.rationale}
                    </div>

                    {latestClassification.suggested_tools_json.length > 0 && (
                      <div className="space-y-1">
                        <div className="text-xs font-medium text-slate-500">
                          Allowlisted Diagnostic Tools Selected
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          {latestClassification.suggested_tools_json.map((tool) => (
                            <Badge key={tool} variant="secondary" className="font-mono text-[11px]">
                              {tool}
                            </Badge>
                          ))}
                        </div>
                      </div>
                    )}
                  </>
                )}
              </CardContent>
            </Card>
          </div>

          {/* Follow-up Missing Information Questions */}
          {missingInfoQuestions.length > 0 && (
            <Card className="border-[#CEDAE8] bg-[#E6ECF3]/35">
              <CardHeader className="pb-2">
                <CardTitle className="text-sm flex items-center gap-2 text-[#1D3557]">
                  <HelpCircle className="h-4 w-4 text-[#1D3557]" />
                  Follow-up Missing Information Questions
                </CardTitle>
              </CardHeader>
              <CardContent>
                <ul className="list-disc pl-5 space-y-1 text-sm text-slate-700">
                  {missingInfoQuestions.map((q, idx) => (
                    <li key={idx}>{q}</li>
                  ))}
                </ul>
              </CardContent>
            </Card>
          )}

          {/* Evidence-Grounded Diagnosis Breakdown */}
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>Evidence-Grounded Root Cause Diagnosis</CardTitle>
                  <CardDescription>
                    Strictly separates empirically observed diagnostic outputs from hypotheses and assumptions
                  </CardDescription>
                </div>
                {latestInvestigation && (
                  <div className="flex items-center gap-2">
                    <StatusBadge status={latestInvestigation.status} />
                    {latestInvestigation.is_fallback && (
                      <Badge variant="warning">Heuristic Fallback</Badge>
                    )}
                  </div>
                )}
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              {!latestInvestigation ? (
                <div className="py-6 text-center text-sm text-slate-500">
                  No structured investigation session recorded yet.
                </div>
              ) : (
                <>
                  <div className="rounded-md border border-slate-200 bg-slate-50 p-3.5 text-sm text-slate-800">
                    <span className="font-semibold text-slate-900">Executive Summary: </span>
                    {latestInvestigation.summary}
                  </div>

                  <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                    {/* Confirmed Findings */}
                    <div className="rounded-lg border border-emerald-200 bg-emerald-50/50 p-4 space-y-2">
                      <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-emerald-800">
                        <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                        Confirmed Findings
                      </div>
                      {latestInvestigation.confirmed_findings_json.length === 0 ? (
                        <p className="text-xs text-slate-500">
                          No diagnostic findings confirmed yet.
                        </p>
                      ) : (
                        <ul className="space-y-1.5 text-xs text-emerald-950">
                          {latestInvestigation.confirmed_findings_json.map((item, idx) => (
                            <li key={idx} className="flex items-start gap-1.5">
                              <span className="mt-1 h-1.5 w-1.5 rounded-full bg-emerald-600 shrink-0" />
                              <span className="break-words">{item}</span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>

                    {/* Probable Causes */}
                    <div className="rounded-lg border border-amber-200 bg-amber-50/50 p-4 space-y-2">
                      <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-amber-800">
                        <AlertTriangle className="h-4 w-4 text-amber-600" />
                        Probable Causes
                      </div>
                      {latestInvestigation.probable_causes_json.length === 0 ? (
                        <p className="text-xs text-slate-500">None identified.</p>
                      ) : (
                        <ul className="space-y-1.5 text-xs text-amber-950">
                          {latestInvestigation.probable_causes_json.map((item, idx) => (
                            <li key={idx} className="flex items-start gap-1.5">
                              <span className="mt-1 h-1.5 w-1.5 rounded-full bg-amber-600 shrink-0" />
                              <span className="break-words">{item}</span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>

                    {/* Unverified Assumptions */}
                    <div className="rounded-lg border border-dashed border-slate-300 bg-slate-50 p-4 space-y-2">
                      <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-700">
                        <HelpCircle className="h-4 w-4 text-slate-500" />
                        Unverified Assumptions
                      </div>
                      {latestInvestigation.unverified_assumptions_json.length === 0 ? (
                        <p className="text-xs text-slate-500">None flagged.</p>
                      ) : (
                        <ul className="space-y-1.5 text-xs text-slate-700">
                          {latestInvestigation.unverified_assumptions_json.map((item, idx) => (
                            <li key={idx} className="flex items-start gap-1.5">
                              <span className="mt-1 h-1.5 w-1.5 rounded-full bg-slate-400 shrink-0" />
                              <span className="break-words">{item}</span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  </div>

                  {/* Impact Estimate & Solution Reasoning */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-1">
                    <div className="rounded-md border border-slate-200 p-3.5 space-y-1.5">
                      <div className="text-xs font-semibold text-slate-700">
                        Solution Reasoning &amp; Impact Estimate
                      </div>
                      {typeof snapshotDiagnosis.solution_reasoning === "string" &&
                        snapshotDiagnosis.solution_reasoning && (
                          <p className="text-xs text-slate-700">
                            <strong>Reasoning:</strong>{" "}
                            {snapshotDiagnosis.solution_reasoning}
                          </p>
                        )}
                      {typeof snapshotDiagnosis.estimated_impact === "string" &&
                        snapshotDiagnosis.estimated_impact && (
                          <p className="text-xs text-slate-700">
                            <strong>Estimated Impact:</strong>{" "}
                            {snapshotDiagnosis.estimated_impact}
                          </p>
                        )}
                      {!snapshotDiagnosis.solution_reasoning &&
                        !snapshotDiagnosis.estimated_impact && (
                          <p className="text-xs text-slate-600">
                            {latestInvestigation.summary}
                          </p>
                        )}
                    </div>

                    <div className="rounded-md border border-slate-200 p-3.5 space-y-1.5">
                      <div className="text-xs font-semibold text-slate-700">
                        Recommended Next Steps
                      </div>
                      {latestInvestigation.recommended_next_steps_json.length === 0 ? (
                        <p className="text-xs text-slate-500">No follow-up steps listed.</p>
                      ) : (
                        <ul className="list-disc pl-4 space-y-1 text-xs text-slate-700">
                          {latestInvestigation.recommended_next_steps_json.map((s, idx) => (
                            <li key={idx}>{s}</li>
                          ))}
                        </ul>
                      )}
                    </div>
                  </div>
                </>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        {/* Tab 2: Diagnostics & Tools History */}
        <TabsContent value="diagnostics" className="space-y-4">
          {staff && (
            <Card>
              <CardHeader>
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <CardTitle className="text-base flex items-center gap-2">
                      <Play className="h-4 w-4 text-[#111111]" />
                      Run Allowlisted Category 1 Diagnostic Tool
                    </CardTitle>
                    <CardDescription>
                      Strictly schema-validated read-only diagnostics executed against simulated enterprise infrastructure.
                    </CardDescription>
                  </div>
                  <SimulatedBadge />
                </div>
              </CardHeader>
              <CardContent>
                <form
                  onSubmit={handleRunDiagnostic}
                  className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 items-end"
                >
                  <div className="space-y-1 lg:col-span-2">
                    <label className="text-xs font-medium text-slate-700">
                      Diagnostic Tool
                    </label>
                    <Select
                      value={selectedDiagTool}
                      onValueChange={setSelectedDiagTool}
                    >
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {(tools.length > 0
                          ? tools
                          : [
                              { name: "network_ping", domain: "network" },
                              { name: "dns_lookup", domain: "network" },
                              { name: "check_port", domain: "network" },
                              { name: "http_health_check", domain: "network" },
                              { name: "get_host_metrics", domain: "system" },
                              { name: "check_service_status", domain: "system" },
                              { name: "inspect_logs", domain: "system" },
                              { name: "check_disk_usage", domain: "system" },
                              { name: "get_account_status", domain: "account" },
                              { name: "check_mfa_status", domain: "account" },
                              { name: "get_app_diagnostics", domain: "application" },
                            ]
                        ).map((t) => (
                          <SelectItem key={t.name} value={t.name}>
                            {t.name} ({t.domain})
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="space-y-1">
                    <label className="text-xs font-medium text-slate-700">
                      {selectedDiagTool === "get_account_status" ||
                      selectedDiagTool === "check_mfa_status"
                        ? "Username / Account"
                        : "Target Host"}
                    </label>
                    <Input
                      required
                      value={diagTarget}
                      onChange={(e) => setDiagTarget(e.target.value)}
                      placeholder="app-api-01"
                    />
                  </div>

                  {(selectedDiagTool === "check_service_status" ||
                    selectedDiagTool === "inspect_logs" ||
                    selectedDiagTool === "get_app_diagnostics") && (
                    <div className="space-y-1">
                      <label className="text-xs font-medium text-slate-700">
                        Service {selectedDiagTool === "check_service_status" ? "*" : "(optional)"}
                      </label>
                      <Input
                        required={selectedDiagTool === "check_service_status"}
                        value={diagService}
                        onChange={(e) => setDiagService(e.target.value)}
                        placeholder="api-gateway"
                      />
                    </div>
                  )}

                  {selectedDiagTool === "check_port" && (
                    <div className="space-y-1">
                      <label className="text-xs font-medium text-slate-700">Port</label>
                      <Input
                        type="number"
                        min={1}
                        max={65535}
                        value={diagPort}
                        onChange={(e) => setDiagPort(e.target.value)}
                      />
                    </div>
                  )}

                  {selectedDiagTool === "http_health_check" && (
                    <div className="space-y-1">
                      <label className="text-xs font-medium text-slate-700">HTTP Path</label>
                      <Input
                        value={diagPath}
                        onChange={(e) => setDiagPath(e.target.value)}
                      />
                    </div>
                  )}

                  {selectedDiagTool === "inspect_logs" && (
                    <div className="space-y-1">
                      <label className="text-xs font-medium text-slate-700">Lines</label>
                      <Input
                        type="number"
                        min={1}
                        max={200}
                        value={diagLines}
                        onChange={(e) => setDiagLines(e.target.value)}
                      />
                    </div>
                  )}

                  <div>
                    <Button type="submit" disabled={runningDiag} className="w-full">
                      <Play className="h-3.5 w-3.5" />
                      {runningDiag ? "Running..." : "Run Tool"}
                    </Button>
                  </div>
                </form>
              </CardContent>
            </Card>
          )}

          <Card>
            <CardHeader>
              <CardTitle>Diagnostic Execution History</CardTitle>
              <CardDescription>
                Click any row to inspect structured findings and raw JSON tool telemetry.
              </CardDescription>
            </CardHeader>
            <CardContent className="p-0">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-8" />
                    <TableHead>Tool</TableHead>
                    <TableHead>Target</TableHead>
                    <TableHead>Phase</TableHead>
                    <TableHead>Source</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Duration</TableHead>
                    <TableHead>Executed</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {detail.diagnostics.length === 0 ? (
                    <TableRow>
                      <TableCell colSpan={8} className="py-8 text-center text-slate-400">
                        No diagnostic tool runs recorded for this ticket yet.
                      </TableCell>
                    </TableRow>
                  ) : (
                    detail.diagnostics.map((diag) => {
                      const expanded = Boolean(expandedDiagIds[diag.id]);
                      return (
                        <React.Fragment key={diag.id}>
                          <TableRow
                            className="cursor-pointer"
                            onClick={() => toggleDiagExpand(diag.id)}
                          >
                            <TableCell>
                              {expanded ? (
                                <ChevronDown className="h-4 w-4 text-slate-500" />
                              ) : (
                                <ChevronRight className="h-4 w-4 text-slate-500" />
                              )}
                            </TableCell>
                            <TableCell className="font-mono text-xs font-semibold text-slate-900">
                              {diag.tool_name}
                            </TableCell>
                            <TableCell className="font-mono text-xs text-slate-600">
                              {diag.target_system || "—"}
                            </TableCell>
                            <TableCell>
                              <Badge
                                variant={
                                  diag.phase === "verification" ? "purple" : "info"
                                }
                              >
                                {diag.phase}
                              </Badge>
                            </TableCell>
                            <TableCell>
                              {diag.is_simulated ? (
                                <SimulatedBadge />
                              ) : (
                                <Badge variant="secondary">Live</Badge>
                              )}
                            </TableCell>
                            <TableCell>
                              <StatusBadge status={diag.status} />
                            </TableCell>
                            <TableCell className="text-xs text-slate-500 tabular-nums">
                              {diag.duration_ms !== null &&
                              diag.duration_ms !== undefined
                                ? `${Math.round(diag.duration_ms)} ms`
                                : "—"}
                            </TableCell>
                            <TableCell className="text-xs text-slate-500 whitespace-nowrap">
                              {formatDateTime(diag.executed_at)}
                            </TableCell>
                          </TableRow>
                          {expanded && (
                            <TableRow className="bg-slate-50/80 hover:bg-slate-50/80">
                              <TableCell colSpan={8} className="p-4">
                                <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
                                  <div>
                                    <div className="text-[11px] font-semibold uppercase text-slate-500 mb-1">
                                      Findings JSON
                                    </div>
                                    <pre className="rounded-xl bg-[#141413] text-[#F8F7F5] p-3 text-xs font-mono overflow-x-auto max-h-60">
                                      {JSON.stringify(diag.findings_json, null, 2)}
                                    </pre>
                                  </div>
                                  <div>
                                    <div className="text-[11px] font-semibold uppercase text-slate-500 mb-1">
                                      Raw Output &amp; Parameters
                                    </div>
                                    <pre className="rounded-xl bg-[#141413] text-[#F8F7F5] p-3 text-xs font-mono overflow-x-auto max-h-60">
                                      {JSON.stringify(
                                        {
                                          parameters: diag.parameters_json,
                                          raw_output: diag.raw_output_json,
                                        },
                                        null,
                                        2
                                      )}
                                    </pre>
                                  </div>
                                </div>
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
        </TabsContent>

        {/* Tab 3: Remediation & Verification */}
        <TabsContent value="remediation" className="space-y-4">
          {/* Post-Execution Verification Outcome Banner */}
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>Post-Execution Verification Outcome</CardTitle>
                  <CardDescription>
                    Pre-remediation vs. post-remediation telemetry comparison before resolution
                  </CardDescription>
                </div>
                {ticket.verification_outcome && (
                  <StatusBadge status={ticket.verification_outcome} />
                )}
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              {ticket.resolution_summary && (
                <div className="rounded-md border border-emerald-200 bg-emerald-50/70 p-3 text-sm text-emerald-950">
                  <strong>Resolution Summary: </strong>
                  {ticket.resolution_summary}
                </div>
              )}

              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                <div className="rounded-lg border border-slate-200 p-3.5 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold uppercase tracking-wider text-slate-600">
                      Pre-Execution Initial Diagnostics ({initialDiagnostics.length})
                    </span>
                    <Badge variant="info">Before</Badge>
                  </div>
                  {initialDiagnostics.length === 0 ? (
                    <p className="text-xs text-slate-400">No initial diagnostics logged.</p>
                  ) : (
                    <div className="space-y-2">
                      {initialDiagnostics.slice(-3).map((d: DiagnosticResult) => (
                        <div
                          key={d.id}
                          className="rounded border border-slate-100 bg-slate-50 p-2.5 text-xs space-y-1"
                        >
                          <div className="flex items-center justify-between font-mono font-semibold text-slate-800">
                            <span>
                              {d.tool_name} ({d.target_system})
                            </span>
                            <SimulatedBadge />
                          </div>
                          <pre className="font-mono text-[11px] text-slate-600 overflow-x-auto whitespace-pre-wrap">
                            {JSON.stringify(d.findings_json, null, 2)}
                          </pre>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="rounded-lg border border-slate-200 p-3.5 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold uppercase tracking-wider text-slate-600">
                      Post-Execution Verification Checks ({verificationDiagnostics.length})
                    </span>
                    <Badge variant="purple">After</Badge>
                  </div>
                  {verificationDiagnostics.length === 0 ? (
                    <p className="text-xs text-slate-400">
                      Post-execution verification has not run yet (runs automatically after remediation execution).
                    </p>
                  ) : (
                    <div className="space-y-2">
                      {verificationDiagnostics.map((d: DiagnosticResult) => (
                        <div
                          key={d.id}
                          className="rounded border border-emerald-200 bg-emerald-50/40 p-2.5 text-xs space-y-1"
                        >
                          <div className="flex items-center justify-between font-mono font-semibold text-emerald-900">
                            <span>
                              {d.tool_name} ({d.target_system})
                            </span>
                            <SimulatedBadge />
                          </div>
                          <pre className="font-mono text-[11px] text-emerald-800 overflow-x-auto whitespace-pre-wrap">
                            {JSON.stringify(d.findings_json, null, 2)}
                          </pre>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </CardContent>
          </Card>

          {/* Remediation Proposals */}
          <div className="space-y-3">
            <h3 className="text-sm font-semibold text-slate-800">
              Remediation Proposals ({detail.remediation_proposals.length})
            </h3>
            {detail.remediation_proposals.length === 0 ? (
              <Card>
                <CardContent className="py-8 text-center text-sm text-slate-400">
                  No remediation proposals generated yet.
                </CardContent>
              </Card>
            ) : (
              detail.remediation_proposals.map((prop) => {
                const linkedApproval = detail.approval_requests.find(
                  (a) => a.proposal_id === prop.id
                );
                return (
                  <Card key={prop.id}>
                    <CardHeader className="pb-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <CardTitle className="text-base">{prop.title}</CardTitle>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <StatusBadge status={prop.status} />
                          <RiskBadge risk={prop.risk_level} />
                          <Badge
                            variant={
                              prop.execution_category.includes("category_2")
                                ? "warning"
                                : "info"
                            }
                          >
                            {prop.execution_category.includes("category_2")
                              ? "Category 2 · Approval Required"
                              : "Category 1 · Auto-Permitted"}
                          </Badge>
                        </div>
                      </div>
                      <CardDescription>{prop.description}</CardDescription>
                    </CardHeader>
                    <CardContent className="space-y-3 text-xs">
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                        <div className="rounded border border-slate-200 bg-slate-50 p-3 space-y-1">
                          <div className="font-semibold text-slate-700">
                            Policy Reason &amp; Target
                          </div>
                          <p className="text-slate-600">{prop.policy_reason}</p>
                          <div className="pt-1 font-mono text-slate-800">
                            Tool: <strong>{prop.tool_name}</strong> · Target:{" "}
                            <strong>{prop.target_system}</strong>
                          </div>
                        </div>

                        <div className="rounded border border-slate-200 bg-slate-50 p-3 space-y-1">
                          <div className="font-semibold text-slate-700">
                            Rollback Plan &amp; Verification Checks
                          </div>
                          <p className="text-slate-600">
                            {prop.rollback_plan || "Standard service rollback"}
                          </p>
                          {prop.verification_checks_json.length > 0 && (
                            <div className="flex flex-wrap gap-1 pt-1">
                              {prop.verification_checks_json.map((chk) => (
                                <Badge key={chk} variant="outline" className="font-mono text-[10px]">
                                  {chk}
                                </Badge>
                              ))}
                            </div>
                          )}
                        </div>
                      </div>

                      <div className="rounded border border-slate-200 p-3 space-y-1.5">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-semibold text-slate-700 flex items-center gap-1.5">
                            <Lock className="h-3.5 w-3.5 text-slate-500" />
                            Parameter Integrity Hash (SHA-256)
                          </span>
                          <code className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-800 break-all">
                            {prop.parameters_hash}
                          </code>
                        </div>
                        <pre className="rounded-xl bg-[#141413] text-[#F8F7F5] p-3 font-mono text-[11px] overflow-x-auto">
                          {JSON.stringify(prop.parameters_json, null, 2)}
                        </pre>
                      </div>

                      {staff && linkedApproval?.status === "pending" && (
                        <div className="flex items-center justify-between rounded-md border border-amber-200 bg-amber-50 px-3 py-2">
                          <span className="text-amber-900 font-medium">
                            Human approval challenge is currently pending review.
                          </span>
                          <Button
                            size="sm"
                            onClick={() => onNavigate("/approvals")}
                          >
                            Review in Approval Centre
                          </Button>
                        </div>
                      )}
                    </CardContent>
                  </Card>
                );
              })
            )}
          </div>

          {/* Tool Executions Log */}
          <Card>
            <CardHeader>
              <CardTitle className="text-base">
                Remediation Tool Executions ({detail.tool_executions.length})
              </CardTitle>
            </CardHeader>
            <CardContent className="p-0">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Tool</TableHead>
                    <TableHead>Category</TableHead>
                    <TableHead>SHA-256 Hash</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Source</TableHead>
                    <TableHead>Executed</TableHead>
                    <TableHead>Output</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {detail.tool_executions.length === 0 ? (
                    <TableRow>
                      <TableCell colSpan={7} className="py-6 text-center text-slate-400">
                        No remediation tools executed yet.
                      </TableCell>
                    </TableRow>
                  ) : (
                    detail.tool_executions.map((exec) => (
                      <TableRow key={exec.id}>
                        <TableCell className="font-mono text-xs font-semibold">
                          {exec.tool_name}
                        </TableCell>
                        <TableCell className="text-xs">
                          {exec.execution_category}
                        </TableCell>
                        <TableCell className="font-mono text-[11px] text-slate-500">
                          {exec.parameters_hash.slice(0, 14)}…
                        </TableCell>
                        <TableCell>
                          <StatusBadge status={exec.status} />
                        </TableCell>
                        <TableCell>
                          {exec.is_simulated ? <SimulatedBadge /> : <Badge>Live</Badge>}
                        </TableCell>
                        <TableCell className="text-xs text-slate-500 whitespace-nowrap">
                          {formatDateTime(exec.executed_at)}
                        </TableCell>
                        <TableCell className="max-w-xs">
                          <pre className="font-mono text-[11px] text-slate-700 whitespace-pre-wrap break-all max-h-40 overflow-y-auto">
                            {exec.error_message || JSON.stringify(exec.output_json, null, 2)}
                          </pre>
                        </TableCell>
                      </TableRow>
                    ))
                  )}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </TabsContent>

        {/* Tab 4: 15-Stage LangGraph Workflow State */}
        <TabsContent value="workflow" className="space-y-4">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>15-Stage LangGraph Workflow Persistence</CardTitle>
                  <CardDescription>
                    DB-backed resumable state checkpoints supporting human-in-the-loop pause &amp; resume
                  </CardDescription>
                </div>
                {latestWorkflow && <StatusBadge status={latestWorkflow.status} />}
              </div>
            </CardHeader>
            <CardContent className="space-y-5">
              {!latestWorkflow ? (
                <p className="text-sm text-slate-500">
                  No persisted LangGraph workflow checkpoint found for this ticket yet.
                </p>
              ) : (
                <>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
                    <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                      <div className="text-slate-500">Workflow ID</div>
                      <div className="mt-1 font-mono font-semibold text-slate-900 truncate">
                        {latestWorkflow.workflow_id}
                      </div>
                    </div>
                    <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                      <div className="text-slate-500">Current Stage</div>
                      <div className="mt-1 font-mono font-semibold text-[#111111]">
                        {latestWorkflow.current_node}
                      </div>
                    </div>
                    <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                      <div className="text-slate-500">Persistence Status</div>
                      <div className="mt-1">
                        <StatusBadge status={latestWorkflow.status} />
                      </div>
                    </div>
                    <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                      <div className="text-slate-500">Retry Count</div>
                      <div className="mt-1 font-semibold text-slate-900 tabular-nums">
                        {latestWorkflow.retry_count}
                      </div>
                    </div>
                  </div>

                  {latestWorkflow.last_error && (
                    <div className="rounded-md border border-red-200 bg-red-50 p-3 text-xs text-red-800">
                      <strong>Last Error: </strong>
                      {latestWorkflow.last_error}
                    </div>
                  )}

                  {/* 15-Stage Grid */}
                  {(() => {
                    const rawHistory = Array.isArray(snapshot.stage_history)
                      ? (snapshot.stage_history as Array<{
                          node?: string;
                          status?: string;
                          summary?: string;
                          timestamp?: string;
                        }>)
                      : [];
                    const historyByNode = new Map<
                      string,
                      { status?: string; summary?: string; timestamp?: string }
                    >();
                    for (const item of rawHistory) {
                      if (item?.node) {
                        historyByNode.set(normalizeStageId(item.node), item);
                      }
                    }
                    return (
                      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                        {LANGGRAPH_STAGES.map((stage, idx) => {
                          const hist = historyByNode.get(stage.id);
                          const isCurrent =
                            !isWorkflowCompleted && stage.id === activeStageId;
                          const isDone =
                            isWorkflowCompleted ||
                            hist?.status === "completed" ||
                            (activeStageIndex >= 0 && idx < activeStageIndex);
                          return (
                            <div
                              key={stage.id}
                              className={cn(
                                "rounded-lg border p-3 transition-colors",
                                isCurrent
                                  ? "border-amber-400 bg-amber-50/70 shadow-sm"
                                  : isDone
                                    ? "border-emerald-200 bg-emerald-50/40"
                                    : "border-slate-200 bg-white"
                              )}
                            >
                              <div className="flex items-center justify-between gap-2">
                                <span className="text-xs font-semibold text-slate-900">
                                  {stage.order}. {stage.label}
                                </span>
                                {isCurrent ? (
                                  <Badge variant="warning" className="text-[10px]">
                                    {latestWorkflow.status === "paused_for_approval"
                                      ? "Paused"
                                      : "Active"}
                                  </Badge>
                                ) : isDone ? (
                                  <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0" />
                                ) : (
                                  <Cpu className="h-3.5 w-3.5 text-slate-300 shrink-0" />
                                )}
                              </div>
                              <p className="mt-1 text-[11px] text-slate-600 leading-snug">
                                {hist?.summary || stage.description}
                              </p>
                              {hist?.timestamp && (
                                <div className="mt-1 text-[10px] font-mono text-slate-400">
                                  {formatDateTime(hist.timestamp)}
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    );
                  })()}

                  <div>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => setShowSnapshotJson((s) => !s)}
                    >
                      <Activity className="h-3.5 w-3.5" />
                      {showSnapshotJson
                        ? "Hide State Snapshot JSON"
                        : "Inspect Persisted State Snapshot JSON"}
                    </Button>
                    {showSnapshotJson && (
                      <pre className="mt-3 rounded-xl bg-[#141413] text-[#F8F7F5] p-3.5 text-xs font-mono overflow-x-auto max-h-96">
                        {JSON.stringify(latestWorkflow.state_snapshot_json, null, 2)}
                      </pre>
                    )}
                  </div>
                </>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        {/* Tab 5: Ticket Conversation */}
        <TabsContent value="conversation" className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle>Ticket Conversation &amp; Notes</CardTitle>
              <CardDescription>
                Chronological updates from reporter, AI agent, and IT support engineers
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {detail.messages.length === 0 ? (
                <p className="text-sm text-slate-400">No messages posted yet.</p>
              ) : (
                <div className="space-y-3">
                  {detail.messages.map((msg) => (
                    <div
                      key={msg.id}
                      className={cn(
                        "rounded-lg border p-3.5 space-y-1.5",
                        msg.is_internal
                          ? "border-amber-200 bg-amber-50/50"
                          : msg.sender_type === "ai_agent"
                            ? "border-[#CEDAE8] bg-[#E6ECF3]/40"
                            : "border-slate-200 bg-white"
                      )}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-slate-900">
                            {msg.sender_name ||
                              msg.sender_email ||
                              (msg.sender_type === "ai_agent"
                                ? "Kestrel Softwares AI Agent"
                                : "System")}
                          </span>
                          <Badge variant="outline" className="text-[10px]">
                            {msg.sender_type}
                          </Badge>
                          {msg.is_internal && (
                            <Badge variant="warning" className="text-[10px]">
                              Internal Note
                            </Badge>
                          )}
                        </div>
                        <span className="text-slate-400">
                          {formatDateTime(msg.created_at)}
                        </span>
                      </div>
                      <p className="text-sm text-slate-800 whitespace-pre-wrap leading-relaxed">
                        {msg.body}
                      </p>
                    </div>
                  ))}
                </div>
              )}

              <form
                onSubmit={handleSendMessage}
                className="border-t border-slate-200 pt-4 space-y-3"
              >
                <Textarea
                  placeholder="Write a comment or troubleshooting update..."
                  rows={3}
                  value={replyBody}
                  onChange={(e) => setReplyBody(e.target.value)}
                />
                <div className="flex flex-wrap items-center justify-between gap-3">
                  {staff ? (
                    <label className="flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={replyInternal}
                        onChange={(e) => setReplyInternal(e.target.checked)}
                        className="rounded border-slate-300 text-amber-600 focus:ring-amber-600"
                      />
                      Mark as Internal Engineering Note (hidden from Employee view)
                    </label>
                  ) : (
                    <span className="text-xs text-slate-400">
                      Visible to assigned support engineers
                    </span>
                  )}

                  <Button type="submit" disabled={sendingReply || !replyBody.trim()}>
                    <Send className="h-4 w-4" />
                    {sendingReply ? "Sending..." : "Post Reply"}
                  </Button>
                </div>
              </form>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      {/* Reopen Dialog */}
      <Dialog open={reopenOpen} onOpenChange={setReopenOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Reopen Ticket {ticket.ticket_number}</DialogTitle>
            <DialogDescription>
              Provide a clear reason why this incident requires further investigation.
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={handleReopenSubmit} className="space-y-4">
            <Textarea
              required
              minLength={3}
              rows={3}
              placeholder="e.g., Errors returned after 15 minutes under production load..."
              value={reopenReason}
              onChange={(e) => setReopenReason(e.target.value)}
            />
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => setReopenOpen(false)}
              >
                Cancel
              </Button>
              <Button type="submit" variant="destructive" disabled={reopening}>
                {reopening ? "Reopening..." : "Reopen Ticket"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      {/* Confirm Resolution Dialog */}
      <Dialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {confirmResolvedChoice
                ? `Confirm Resolution for ${ticket.ticket_number}`
                : `Report Persistent Issue on ${ticket.ticket_number}`}
            </DialogTitle>
            <DialogDescription>
              {confirmResolvedChoice
                ? "Confirming resolution closes this incident ticket and records your sign-off."
                : "Reporting that the issue persists reopens the ticket for follow-up engineering review."}
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={handleConfirmResolutionSubmit} className="space-y-4">
            <Textarea
              rows={3}
              placeholder="Optional verification comment..."
              value={confirmComment}
              onChange={(e) => setConfirmComment(e.target.value)}
            />
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => setConfirmOpen(false)}
              >
                Cancel
              </Button>
              <Button
                type="submit"
                variant={confirmResolvedChoice ? "success" : "destructive"}
                disabled={confirming}
              >
                <ShieldCheck className="h-4 w-4" />
                {confirming
                  ? "Submitting..."
                  : confirmResolvedChoice
                    ? "Confirm Resolved"
                    : "Mark Issue Persists"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
