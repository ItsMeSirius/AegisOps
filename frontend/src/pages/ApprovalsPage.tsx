import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  ExternalLink,
  Lock,
  RefreshCw,
  ShieldAlert,
  Wrench,
  XCircle,
} from "lucide-react";
import { RiskBadge, StatusBadge } from "@/components/StatusBadges";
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
import { Textarea } from "@/components/ui/input";
import {
  ApiError,
  listApprovals,
  submitApprovalDecision,
} from "@/lib/api";
import { formatDateTime, parseApiDate } from "@/lib/utils";
import type { ApprovalRequest, User } from "@/types/api";

interface ApprovalsPageProps {
  user: User;
  onNavigate: (path: string) => void;
  onApprovalsChanged?: () => void;
}

function formatCountdown(expiresAt: string, nowMs: number): {
  label: string;
  expired: boolean;
} {
  const parsed = parseApiDate(expiresAt);
  if (!parsed) return { label: "Unknown", expired: false };
  const target = parsed.getTime();
  const diffSec = Math.floor((target - nowMs) / 1000);
  if (diffSec <= 0) {
    return { label: "Expired", expired: true };
  }
  const mins = Math.floor(diffSec / 60);
  const secs = diffSec % 60;
  if (mins >= 60) {
    const hrs = Math.floor(mins / 60);
    return { label: `${hrs}h ${mins % 60}m remaining`, expired: false };
  }
  return { label: `${mins}m ${secs}s remaining`, expired: false };
}

export function ApprovalsPage({
  user,
  onNavigate,
  onApprovalsChanged,
}: ApprovalsPageProps) {
  const [approvals, setApprovals] = useState<ApprovalRequest[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("pending");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [resultBanner, setResultBanner] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());

  // Decision dialog state
  const [activeApproval, setActiveApproval] = useState<ApprovalRequest | null>(null);
  const [decisionMode, setDecisionMode] = useState<
    "approved" | "rejected" | "modification_requested"
  >("approved");
  const [decisionComment, setDecisionComment] = useState("");
  const [modifiedParamsText, setModifiedParamsText] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const loadApprovals = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await listApprovals(statusFilter);
      setApprovals(res.items);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.detail
          : "Failed to load approval requests."
      );
    } finally {
      setLoading(false);
    }
  }, [statusFilter]);

  useEffect(() => {
    void loadApprovals();
  }, [loadApprovals]);

  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);

  const openDecisionDialog = (
    approval: ApprovalRequest,
    mode: "approved" | "rejected" | "modification_requested"
  ) => {
    setActiveApproval(approval);
    setDecisionMode(mode);
    setDecisionComment("");
    setModifiedParamsText(JSON.stringify(approval.parameters_json, null, 2));
    setError(null);
    setResultBanner(null);
  };

  const handleDecisionSubmit = async () => {
    if (!activeApproval) return;
    setError(null);

    let modifiedParams: Record<string, unknown> | undefined;
    if (decisionMode === "modification_requested" && modifiedParamsText.trim()) {
      try {
        modifiedParams = JSON.parse(modifiedParamsText) as Record<string, unknown>;
      } catch {
        setError("Modified parameters must be valid JSON.");
        return;
      }
    }

    if (decisionMode !== "approved" && !decisionComment.trim()) {
      setError("Please include a comment explaining your rejection or modification request.");
      return;
    }

    setSubmitting(true);
    try {
      const res = await submitApprovalDecision(activeApproval.id, {
        decision: decisionMode,
        comment: decisionComment.trim() || "Approved via Enterprise Approval Centre",
        modified_parameters: modifiedParams,
      });

      setActiveApproval(null);
      await loadApprovals();
      onApprovalsChanged?.();

      setResultBanner(
        res.message ||
          (decisionMode === "approved"
            ? `Approval executed (${res.execution?.status ?? "processed"}) · Verification: ${res.verification_outcome ?? "completed"}`
            : `Decision "${decisionMode}" recorded.`)
      );
    } catch (err) {
      setActiveApproval(null);
      if (err instanceof ApiError) {
        setError(
          `[${err.status}] ${err.detail} — Operation blocked by backend integrity/RBAC gate.`
        );
      } else {
        setError("Approval decision failed unexpectedly.");
      }
      await loadApprovals();
      onApprovalsChanged?.();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold text-slate-900">
            Human Approval Centre
          </h2>
          <p className="text-sm text-slate-500">
            Parameter-bound, expiring, single-use authorization gate for Category 2 production remediations.
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void loadApprovals()}
          disabled={loading}
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </Button>
      </div>

      {/* Filter Pills */}
      <div className="flex flex-wrap items-center gap-2">
        {[
          { value: "pending", label: "Pending Review" },
          { value: "all", label: "All History" },
          { value: "consumed", label: "Consumed / Executed" },
          { value: "rejected", label: "Rejected" },
          { value: "modification_requested", label: "Modification Requested" },
          { value: "expired", label: "Expired" },
        ].map((tab) => (
          <Button
            key={tab.value}
            type="button"
            size="sm"
            variant={statusFilter === tab.value ? "default" : "outline"}
            onClick={() => setStatusFilter(tab.value)}
          >
            {tab.label}
          </Button>
        ))}
      </div>

      {error && (
        <div className="flex items-start gap-2.5 rounded-lg border border-red-300 bg-red-50 p-4 text-sm text-red-900">
          <ShieldAlert className="h-5 w-5 text-red-600 shrink-0 mt-0.5" />
          <div>
            <div className="font-semibold">Approval Action Rejected / Blocked</div>
            <div className="text-xs mt-0.5">{error}</div>
          </div>
        </div>
      )}

      {resultBanner && (
        <div className="flex items-start gap-2.5 rounded-lg border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-900">
          <CheckCircle2 className="h-5 w-5 text-emerald-600 shrink-0 mt-0.5" />
          <span>{resultBanner}</span>
        </div>
      )}

      {approvals.length === 0 ? (
        <Card>
          <CardContent className="py-12 text-center text-sm text-slate-400">
            {loading
              ? "Loading approval requests..."
              : `No ${statusFilter === "all" ? "" : statusFilter.replace(/_/g, " ")} approval challenges found.`}
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-4">
          {approvals.map((appr) => {
            const countdown = formatCountdown(appr.expires_at, nowMs);
            const isActionable = appr.status === "pending" && !countdown.expired;

            return (
              <Card
                key={appr.id}
                className={
                  isActionable ? "border-amber-300 shadow-sm" : "border-slate-200"
                }
              >
                <CardHeader className="pb-3">
                  <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          onClick={() => onNavigate(`/tickets/${appr.ticket_id}`)}
                          className="inline-flex items-center gap-1 font-mono text-xs font-semibold text-[#111111] hover:underline"
                        >
                          {appr.ticket_number || appr.ticket_id}
                          <ExternalLink className="h-3 w-3" />
                        </button>
                        <StatusBadge status={countdown.expired && appr.status === "pending" ? "expired" : appr.status} />
                        <RiskBadge risk={appr.risk_level} />
                        <Badge variant="outline" className="font-mono">
                          {appr.action_name}
                        </Badge>
                        {appr.target_system && (
                          <Badge variant="secondary" className="font-mono">
                            {appr.target_system}
                          </Badge>
                        )}
                      </div>
                      <CardTitle className="text-base">
                        {appr.ticket_subject || `Approval Challenge ${appr.action_name}`}
                      </CardTitle>
                      <CardDescription>
                        Created {formatDateTime(appr.created_at)} · Signed-in reviewer:{" "}
                        <span className="font-medium text-slate-700">{user.email}</span>
                      </CardDescription>
                    </div>

                    <div className="flex items-center gap-2 text-xs shrink-0">
                      {appr.status === "pending" ? (
                        <Badge
                          variant={countdown.expired ? "destructive" : "warning"}
                          className="gap-1.5"
                        >
                          <Clock className="h-3.5 w-3.5" />
                          {countdown.label}
                        </Badge>
                      ) : appr.consumed_at ? (
                        <Badge variant="success">
                          Consumed {formatDateTime(appr.consumed_at)}
                        </Badge>
                      ) : null}
                    </div>
                  </div>
                </CardHeader>

                <CardContent className="space-y-4 text-xs">
                  <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
                    <div className="rounded-md border border-slate-200 bg-slate-50 p-3 space-y-1.5">
                      <div className="font-semibold text-slate-800">Policy Reason</div>
                      <p className="text-slate-700 leading-relaxed">
                        {appr.policy_reason}
                      </p>
                      {appr.ai_reasoning && (
                        <>
                          <div className="pt-1 font-semibold text-slate-800">
                            AI Investigation Context
                          </div>
                          <p className="text-slate-600 leading-relaxed">
                            {appr.ai_reasoning}
                          </p>
                        </>
                      )}
                    </div>

                    <div className="rounded-md border border-slate-200 bg-slate-50 p-3 space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-slate-800 inline-flex items-center gap-1.5">
                          <Lock className="h-3.5 w-3.5 text-slate-500" />
                          SHA-256 Parameter Integrity Hash
                        </span>
                        <code className="rounded bg-white border border-slate-200 px-2 py-0.5 font-mono text-[11px] text-slate-800">
                          {appr.parameters_hash.slice(0, 20)}…
                        </code>
                      </div>
                      <div className="font-mono text-[10px] text-slate-500 break-all">
                        Full digest: {appr.parameters_hash}
                      </div>
                      <div className="font-semibold text-slate-800 pt-1">
                        Bound JSON Parameters
                      </div>
                      <pre className="rounded-xl bg-[#141413] text-[#F8F7F5] p-3 font-mono text-[11px] overflow-x-auto">
                        {JSON.stringify(appr.parameters_json, null, 2)}
                      </pre>
                    </div>
                  </div>

                  {appr.decisions && appr.decisions.length > 0 && (
                    <div className="rounded-md border border-slate-200 p-3 space-y-1.5">
                      <div className="font-semibold text-slate-700">
                        Decision Audit Trail
                      </div>
                      {appr.decisions.map((dec) => (
                        <div
                          key={dec.id}
                          className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-1.5 first:border-0 first:pt-0"
                        >
                          <div className="flex items-center gap-2">
                            <StatusBadge status={dec.decision} />
                            <span className="font-medium text-slate-800">
                              {dec.decided_by_name || dec.decided_by_email || dec.decided_by_id}
                            </span>
                            {dec.comment && (
                              <span className="text-slate-600">— “{dec.comment}”</span>
                            )}
                          </div>
                          <span className="text-slate-400">
                            {formatDateTime(dec.decided_at)}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}

                  {appr.status === "pending" && (
                    <div className="flex flex-wrap items-center justify-end gap-2 pt-1 border-t border-slate-100">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={!isActionable}
                        onClick={() =>
                          openDecisionDialog(appr, "modification_requested")
                        }
                      >
                        <Wrench className="h-3.5 w-3.5" />
                        Request Modification
                      </Button>
                      <Button
                        type="button"
                        variant="destructive"
                        size="sm"
                        disabled={!isActionable}
                        onClick={() => openDecisionDialog(appr, "rejected")}
                      >
                        <XCircle className="h-3.5 w-3.5" />
                        Reject
                      </Button>
                      <Button
                        type="button"
                        variant="success"
                        size="sm"
                        disabled={!isActionable}
                        onClick={() => openDecisionDialog(appr, "approved")}
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        Approve &amp; Execute
                      </Button>
                    </div>
                  )}
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}

      {/* Mandatory Confirmation / Decision Dialog */}
      <Dialog
        open={activeApproval !== null}
        onOpenChange={(open) => {
          if (!open && !submitting) setActiveApproval(null);
        }}
      >
        <DialogContent className="max-w-xl">
          <DialogHeader>
            <DialogTitle>
              {decisionMode === "approved"
                ? "Confirm High-Risk Remediation Approval"
                : decisionMode === "rejected"
                  ? "Reject Remediation Proposal"
                  : "Request Parameter Modification"}
            </DialogTitle>
            <DialogDescription>
              {decisionMode === "approved"
                ? "Verify exact parameters, target system, and risk level before authorizing execution."
                : "Provide an audit comment explaining your decision."}
            </DialogDescription>
          </DialogHeader>

          {activeApproval && (
            <div className="space-y-3 text-xs">
              {decisionMode === "approved" && (
                <div className="flex items-start gap-2 rounded-md border border-amber-300 bg-amber-50 p-3 text-amber-950">
                  <AlertTriangle className="h-4 w-4 text-amber-600 shrink-0 mt-0.5" />
                  <span>
                    Approving immediately triggers backend validation (RBAC, expiry,
                    single-use nonce, and SHA-256 hash verification), executes{" "}
                    <strong className="font-mono">
                      {activeApproval.action_name}
                    </strong>{" "}
                    on{" "}
                    <strong className="font-mono">
                      {activeApproval.target_system}
                    </strong>
                    , and runs post-execution diagnostic verification.
                  </span>
                </div>
              )}

              <div className="rounded-md border border-slate-200 bg-slate-50 p-3 space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-slate-700">
                    Operation &amp; Risk
                  </span>
                  <RiskBadge risk={activeApproval.risk_level} />
                </div>
                <div className="font-mono text-slate-900">
                  {activeApproval.action_name} → {activeApproval.target_system}
                </div>
                <div className="font-mono text-[10px] text-slate-500 break-all">
                  SHA-256: {activeApproval.parameters_hash}
                </div>
                {decisionMode !== "modification_requested" && (
                  <pre className="rounded-xl bg-[#141413] text-[#F8F7F5] p-3 font-mono text-[11px] overflow-x-auto">
                    {JSON.stringify(activeApproval.parameters_json, null, 2)}
                  </pre>
                )}
              </div>

              {decisionMode === "modification_requested" && (
                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-slate-700">
                    Suggested Modified Parameters (JSON)
                  </label>
                  <Textarea
                    rows={5}
                    className="font-mono text-xs"
                    value={modifiedParamsText}
                    onChange={(e) => setModifiedParamsText(e.target.value)}
                  />
                </div>
              )}

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-700">
                  Audit Decision Comment{" "}
                  {decisionMode === "approved" ? "(optional)" : "(required)"}
                </label>
                <Textarea
                  rows={3}
                  placeholder={
                    decisionMode === "approved"
                      ? "Verified blast radius and rollback plan."
                      : "Explain why remediation is rejected or requires modification..."
                  }
                  value={decisionComment}
                  onChange={(e) => setDecisionComment(e.target.value)}
                />
              </div>
            </div>
          )}

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={() => setActiveApproval(null)}
              disabled={submitting}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant={
                decisionMode === "approved"
                  ? "success"
                  : decisionMode === "rejected"
                    ? "destructive"
                    : "default"
              }
              onClick={() => void handleDecisionSubmit()}
              disabled={submitting}
            >
              {submitting
                ? "Processing..."
                : decisionMode === "approved"
                  ? "Authorize & Execute"
                  : decisionMode === "rejected"
                    ? "Confirm Rejection"
                    : "Submit Modification Request"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
