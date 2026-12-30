import React, { useCallback, useEffect, useState } from "react";
import {
  CheckCircle2,
  Cpu,
  HardDrive,
  Lock,
  RefreshCw,
  Save,
  Server,
  Shield,
  Users,
} from "lucide-react";
import {
  RoleBadge,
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
  getAdminPolicy,
  getSimulatedInfra,
  listAdminUsers,
  updateAdminPolicy,
  updateUserRole,
} from "@/lib/api";
import { isAdminRole } from "@/lib/constants";
import { formatDateTime } from "@/lib/utils";
import type {
  PolicyConfig,
  RoleName,
  SimInfraState,
  User,
} from "@/types/api";

interface AdminPageProps {
  user: User;
}

export function AdminPage({ user }: AdminPageProps) {
  const isAdmin = isAdminRole(user.role);
  const [activeTab, setActiveTab] = useState(isAdmin ? "policy" : "infra");

  const [policy, setPolicy] = useState<PolicyConfig | null>(null);
  const [autoRemediate, setAutoRemediate] = useState(true);
  const [requireVerification, setRequireVerification] = useState(true);
  const [expiryMinutes, setExpiryMinutes] = useState("30");
  const [maxRetries, setMaxRetries] = useState("2");
  const [confidenceThreshold, setConfidenceThreshold] = useState("0.7");
  const [cat1ToolsText, setCat1ToolsText] = useState("");
  const [cat2ToolsText, setCat2ToolsText] = useState("");
  const [savingPolicy, setSavingPolicy] = useState(false);

  const [users, setUsers] = useState<User[]>([]);
  const [infra, setInfra] = useState<SimInfraState | null>(null);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const infraRes = await getSimulatedInfra();
      setInfra(infraRes);

      if (isAdmin) {
        const [pol, userList] = await Promise.all([
          getAdminPolicy(),
          listAdminUsers(),
        ]);
        setPolicy(pol);
        setAutoRemediate(pol.auto_remediate_low_risk);
        setRequireVerification(pol.require_post_remediation_verification ?? true);
        setExpiryMinutes(String(pol.approval_expiry_minutes));
        setMaxRetries(String(pol.max_retries));
        setConfidenceThreshold(String(pol.confidence_threshold));
        setCat1ToolsText(pol.category_1_auto_tools.join(", "));
        setCat2ToolsText(pol.category_2_approval_tools.join(", "));
        setUsers(userList);
      }
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.detail
          : "Failed to load governance & infrastructure state."
      );
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleSavePolicy = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!isAdmin) return;
    setSavingPolicy(true);
    setError(null);
    setSuccess(null);

    try {
      const updated = await updateAdminPolicy({
        auto_remediate_low_risk: autoRemediate,
        require_post_remediation_verification: requireVerification,
        approval_expiry_minutes: Number(expiryMinutes) || 30,
        max_retries: Number(maxRetries) || 2,
        confidence_threshold: Number(confidenceThreshold) || 0.7,
        category_1_auto_tools: cat1ToolsText
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
        category_2_approval_tools: cat2ToolsText
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
      });
      setPolicy(updated);
      setSuccess("Risk governance policy saved and audited.");
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to update policy.");
    } finally {
      setSavingPolicy(false);
    }
  };

  const handleRoleChange = async (targetUserId: string, newRole: RoleName) => {
    setError(null);
    setSuccess(null);
    try {
      const updated = await updateUserRole(targetUserId, newRole);
      setUsers((prev) =>
        prev.map((u) => (u.id === targetUserId ? updated : u))
      );
      setSuccess(`Updated role for ${updated.email} to ${updated.role}.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Role update failed.");
    }
  };

  const hosts = infra ? Object.values(infra.hosts ?? {}) : [];
  const accounts = infra ? Object.values(infra.accounts ?? {}) : [];

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold text-slate-900">
            Policy Governance &amp; Simulated Enterprise Infrastructure
          </h2>
          <p className="text-sm text-slate-500">
            Configure risk policy gates, manage RBAC role assignments, and inspect live simulated hosts and accounts.
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void loadAll()}
          disabled={loading}
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </Button>
      </div>

      {error && (
        <div className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </div>
      )}

      {success && (
        <div className="flex items-center gap-2 rounded-md border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800">
          <CheckCircle2 className="h-4 w-4 text-emerald-600" />
          <span>{success}</span>
        </div>
      )}

      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList>
          <TabsTrigger value="infra">
            <Server className="h-4 w-4" />
            Simulated Infrastructure ({hosts.length})
          </TabsTrigger>
          <TabsTrigger value="policy">
            <Shield className="h-4 w-4" />
            Risk Policy
          </TabsTrigger>
          <TabsTrigger value="users">
            <Users className="h-4 w-4" />
            User Roles ({users.length})
          </TabsTrigger>
        </TabsList>

        {/* Simulated Infrastructure Tab */}
        <TabsContent value="infra" className="space-y-5">
          <div className="flex items-center justify-between rounded-lg border border-amber-200 bg-amber-50/70 px-4 py-2.5 text-xs text-amber-900">
            <span>
              Live infrastructure telemetry below is served by the deterministic{" "}
              <strong>Simulated Infrastructure Adapter</strong> and mutates on remediation execution &amp; post-execution verification.
            </span>
            <SimulatedBadge />
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
            {hosts.map((host) => (
              <Card key={host.hostname}>
                <CardHeader className="pb-2">
                  <div className="flex items-center justify-between gap-2">
                    <CardTitle className="text-base font-mono">
                      {host.hostname}
                    </CardTitle>
                    <div className="flex items-center gap-1.5">
                      <SimulatedBadge />
                      <StatusBadge status={host.status} />
                    </div>
                  </div>
                  <CardDescription className="font-mono text-[11px]">
                    {host.ip} · {host.os} · {host.role}
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-3 text-xs">
                  <div className="grid grid-cols-3 gap-2">
                    <div className="rounded border border-slate-200 bg-slate-50 p-2">
                      <div className="text-slate-500 flex items-center gap-1">
                        <Cpu className="h-3 w-3" /> CPU
                      </div>
                      <div className="font-semibold text-slate-900 tabular-nums mt-0.5">
                        {host.cpu_pct}%
                      </div>
                    </div>
                    <div className="rounded border border-slate-200 bg-slate-50 p-2">
                      <div className="text-slate-500">Memory</div>
                      <div className="font-semibold text-slate-900 tabular-nums mt-0.5">
                        {host.memory_pct}%
                      </div>
                    </div>
                    <div className="rounded border border-slate-200 bg-slate-50 p-2">
                      <div className="text-slate-500 flex items-center gap-1">
                        <HardDrive className="h-3 w-3" /> Disk
                      </div>
                      <div
                        className={`font-semibold tabular-nums mt-0.5 ${
                          host.disk_pct >= 85 ? "text-red-600" : "text-slate-900"
                        }`}
                      >
                        {host.disk_pct}%
                      </div>
                    </div>
                  </div>

                  <div className="space-y-1">
                    <div className="font-semibold text-slate-700">Services</div>
                    <div className="space-y-1">
                      {Object.entries(host.services ?? {}).map(([svcName, svc]) => (
                        <div
                          key={svcName}
                          className="flex items-center justify-between rounded border border-slate-100 bg-slate-50 px-2.5 py-1.5"
                        >
                          <span className="font-mono font-medium text-slate-800">
                            {svcName}
                            {svc.port ? `:${svc.port}` : ""}
                          </span>
                          <div className="flex items-center gap-2">
                            {svc.http_status && (
                              <span className="font-mono text-[11px] text-slate-500">
                                HTTP {svc.http_status}
                              </span>
                            )}
                            <StatusBadge status={svc.status} />
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>

                  {host.recent_logs && host.recent_logs.length > 0 && (
                    <div className="space-y-1">
                      <div className="font-semibold text-slate-700">Recent Logs</div>
                      <div className="rounded-xl bg-[#141413] text-white/80 p-2.5 font-mono text-[10px] space-y-0.5 max-h-24 overflow-y-auto">
                        {host.recent_logs.map((line, i) => (
                          <div key={i} className="truncate" title={line}>
                            {line}
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </CardContent>
              </Card>
            ))}
          </div>

          <Card>
            <CardHeader>
              <div className="flex items-center justify-between">
                <div>
                  <CardTitle className="text-base">
                    Simulated Directory Accounts
                  </CardTitle>
                  <CardDescription>
                    Identity status used by account &amp; MFA diagnostic/remediation tools
                  </CardDescription>
                </div>
                <SimulatedBadge />
              </div>
            </CardHeader>
            <CardContent className="p-0">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Username</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Locked</TableHead>
                    <TableHead>Failed Attempts</TableHead>
                    <TableHead>MFA Enrolled</TableHead>
                    <TableHead>MFA Sync Error</TableHead>
                    <TableHead>Directory Host</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {accounts.map((acct) => (
                    <TableRow key={acct.username}>
                      <TableCell className="font-mono text-xs font-semibold">
                        {acct.username}
                      </TableCell>
                      <TableCell>
                        <StatusBadge status={acct.status} />
                      </TableCell>
                      <TableCell>
                        {acct.locked ? (
                          <Badge variant="destructive">Locked</Badge>
                        ) : (
                          <Badge variant="success">Unlocked</Badge>
                        )}
                      </TableCell>
                      <TableCell className="tabular-nums text-xs">
                        {acct.failed_attempts}
                      </TableCell>
                      <TableCell className="text-xs">
                        {acct.mfa_enrolled ? "Yes" : "No"}
                      </TableCell>
                      <TableCell>
                        {acct.mfa_sync_error ? (
                          <Badge variant="warning">Sync Error</Badge>
                        ) : (
                          <Badge variant="success">Healthy</Badge>
                        )}
                      </TableCell>
                      <TableCell className="font-mono text-xs text-slate-600">
                        {acct.directory_host}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </TabsContent>

        {/* Risk Policy Tab */}
        <TabsContent value="policy">
          {!isAdmin ? (
            <Card>
              <CardContent className="py-10 text-center space-y-2">
                <Lock className="h-6 w-6 text-slate-400 mx-auto" />
                <div className="text-sm font-medium text-slate-800">
                  Administrator Role Required
                </div>
                <p className="text-xs text-slate-500">
                  Viewing and modifying the deterministic Risk Governance Policy is restricted to Administrators.
                </p>
              </CardContent>
            </Card>
          ) : (
            <Card>
              <CardHeader>
                <CardTitle>Deterministic Risk Governance Policy</CardTitle>
                <CardDescription>
                  Controls Category 1 (auto-permitted) vs. Category 2 (mandatory human approval) tool boundaries, TTL, and retries.
                </CardDescription>
              </CardHeader>
              <CardContent>
                {!policy ? (
                  <p className="text-sm text-slate-400">Loading policy...</p>
                ) : (
                  <form onSubmit={handleSavePolicy} className="space-y-4">
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                      <div className="space-y-1.5">
                        <label className="text-xs font-medium text-slate-700">
                          Approval Expiry (minutes)
                        </label>
                        <Input
                          type="number"
                          min={1}
                          max={1440}
                          value={expiryMinutes}
                          onChange={(e) => setExpiryMinutes(e.target.value)}
                        />
                      </div>
                      <div className="space-y-1.5">
                        <label className="text-xs font-medium text-slate-700">
                          Max Workflow Retries
                        </label>
                        <Input
                          type="number"
                          min={0}
                          max={10}
                          value={maxRetries}
                          onChange={(e) => setMaxRetries(e.target.value)}
                        />
                      </div>
                      <div className="space-y-1.5">
                        <label className="text-xs font-medium text-slate-700">
                          Confidence Threshold (0.0 – 1.0)
                        </label>
                        <Input
                          type="number"
                          step="0.05"
                          min={0}
                          max={1}
                          value={confidenceThreshold}
                          onChange={(e) => setConfidenceThreshold(e.target.value)}
                        />
                      </div>
                    </div>

                    <div className="flex flex-wrap gap-6 pt-1">
                      <label className="flex items-center gap-2 text-sm text-slate-700 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={autoRemediate}
                          onChange={(e) => setAutoRemediate(e.target.checked)}
                          className="rounded border-black/20 text-[#111111] focus:ring-[#111111]"
                        />
                        <span>
                          Auto-remediate Category 1 low-risk tools (
                          <code className="rounded bg-slate-100 px-1 py-0.5 font-mono text-xs text-slate-800">
                            auto_remediate_low_risk
                          </code>
                          )
                        </span>
                      </label>
                      <label className="flex items-center gap-2 text-sm text-slate-700 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={requireVerification}
                          onChange={(e) => setRequireVerification(e.target.checked)}
                          className="rounded border-black/20 text-[#111111] focus:ring-[#111111]"
                        />
                        Require post-execution diagnostic verification
                      </label>
                    </div>

                    <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                      <div className="space-y-1.5">
                        <label className="text-xs font-medium text-slate-700">
                          Category 1 Auto-Permitted Tools (comma-separated)
                        </label>
                        <Textarea
                          rows={3}
                          className="font-mono text-xs"
                          value={cat1ToolsText}
                          onChange={(e) => setCat1ToolsText(e.target.value)}
                        />
                      </div>
                      <div className="space-y-1.5">
                        <label className="text-xs font-medium text-slate-700">
                          Category 2 Mandatory Human Approval Tools (comma-separated)
                        </label>
                        <Textarea
                          rows={3}
                          className="font-mono text-xs"
                          value={cat2ToolsText}
                          onChange={(e) => setCat2ToolsText(e.target.value)}
                        />
                      </div>
                    </div>

                    <div className="flex justify-end">
                      <Button type="submit" disabled={savingPolicy}>
                        <Save className="h-4 w-4" />
                        {savingPolicy ? "Saving Policy..." : "Save Risk Policy"}
                      </Button>
                    </div>
                  </form>
                )}
              </CardContent>
            </Card>
          )}
        </TabsContent>

        {/* User Roles Tab */}
        <TabsContent value="users">
          {!isAdmin ? (
            <Card>
              <CardContent className="py-10 text-center space-y-2">
                <Lock className="h-6 w-6 text-slate-400 mx-auto" />
                <div className="text-sm font-medium text-slate-800">
                  Administrator Role Required
                </div>
                <p className="text-xs text-slate-500">
                  User RBAC management is restricted to Administrators.
                </p>
              </CardContent>
            </Card>
          ) : (
            <Card>
              <CardHeader>
                <CardTitle>User Role Management</CardTitle>
                <CardDescription>
                  Assign RBAC roles across portal accounts. Changes take effect on subsequent API requests and are logged in the audit trail.
                </CardDescription>
              </CardHeader>
              <CardContent className="p-0">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Full Name</TableHead>
                      <TableHead>Email</TableHead>
                      <TableHead>Department</TableHead>
                      <TableHead>Current Role</TableHead>
                      <TableHead>Last Login</TableHead>
                      <TableHead>Assign Role</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {users.map((u) => (
                      <TableRow key={u.id}>
                        <TableCell className="font-medium text-slate-900">
                          {u.full_name}
                        </TableCell>
                        <TableCell className="font-mono text-xs text-slate-600">
                          {u.email}
                        </TableCell>
                        <TableCell className="text-xs text-slate-600">
                          {u.department}
                        </TableCell>
                        <TableCell>
                          <RoleBadge role={u.role} />
                        </TableCell>
                        <TableCell className="text-xs text-slate-500">
                          {formatDateTime(u.last_login_at)}
                        </TableCell>
                        <TableCell className="w-52">
                          <Select
                            value={u.role}
                            onValueChange={(val) =>
                              void handleRoleChange(u.id, val as RoleName)
                            }
                            disabled={u.id === user.id}
                          >
                            <SelectTrigger className="h-8 text-xs">
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              <SelectItem value="employee">Employee</SelectItem>
                              <SelectItem value="it_support_engineer">
                                IT Support Engineer
                              </SelectItem>
                              <SelectItem value="administrator">
                                Administrator
                              </SelectItem>
                            </SelectContent>
                          </Select>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          )}
        </TabsContent>
      </Tabs>
    </div>
  );
}
