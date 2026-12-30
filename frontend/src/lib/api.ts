import type {
  AgentWorkflowState,
  ApprovalDecisionRequest,
  ApprovalDecisionResponse,
  ApprovalListResponse,
  ApprovalRequest,
  AuditLogItem,
  AuditLogListResponse,
  ChatRequest,
  ChatResponse,
  DashboardSummary,
  DiagnosticResult,
  HealthResponse,
  InvestigationSession,
  LoginRequest,
  PolicyConfig,
  RegisterRequest,
  RemediationProposal,
  RoleName,
  SimInfraState,
  TicketClassification,
  TicketCreateRequest,
  TicketDetail,
  TicketListResponse,
  TicketMessage,
  TicketSummary,
  TokenResponse,
  ToolExecution,
  ToolSpec,
  User,
} from "@/types/api";

const TOKEN_STORAGE_KEY = "aegisops_access_token";
const USER_STORAGE_KEY = "aegisops_user";

export const API_BASE_URL: string = (
  import.meta.env.VITE_API_URL as string | undefined
)?.replace(/\/+$/, "") || "";

export class ApiError extends Error {
  status: number;
  detail: string;
  code?: string;

  constructor(status: number, detail: string, code?: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

export function getStoredToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredSession(token: string, user: User): void {
  try {
    localStorage.setItem(TOKEN_STORAGE_KEY, token);
    localStorage.setItem(USER_STORAGE_KEY, JSON.stringify(user));
  } catch {
    // ignore storage errors in restricted environments
  }
}

export function getStoredUser(): User | null {
  try {
    const raw = localStorage.getItem(USER_STORAGE_KEY);
    if (!raw) return null;
    return JSON.parse(raw) as User;
  } catch {
    return null;
  }
}

export function clearStoredSession(): void {
  try {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
    localStorage.removeItem(USER_STORAGE_KEY);
  } catch {
    // ignore
  }
}

type UnauthorizedHandler = () => void;
let onUnauthorizedCallback: UnauthorizedHandler | null = null;

export function registerUnauthorizedHandler(handler: UnauthorizedHandler): void {
  onUnauthorizedCallback = handler;
}

interface FetchOptions extends RequestInit {
  skipAuth?: boolean;
  skipUnauthorizedHandler?: boolean;
}

export async function apiFetch<T>(
  path: string,
  options: FetchOptions = {}
): Promise<T> {
  const { skipAuth = false, skipUnauthorizedHandler = false, headers, body, ...rest } = options;
  const token = skipAuth ? null : getStoredToken();
  const requestHeaders = new Headers(headers);

  if (token) {
    requestHeaders.set("Authorization", `Bearer ${token}`);
  }

  const isFormData = typeof FormData !== "undefined" && body instanceof FormData;
  if (!isFormData && body !== undefined && !requestHeaders.has("Content-Type")) {
    requestHeaders.set("Content-Type", "application/json");
  }

  const url = `${API_BASE_URL}${path}`;
  const response = await fetch(url, {
    ...rest,
    headers: requestHeaders,
    body,
  });

  if (response.status === 401 && !skipUnauthorizedHandler && !skipAuth) {
    clearStoredSession();
    if (onUnauthorizedCallback) {
      onUnauthorizedCallback();
    }
  }

  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    let code: string | undefined;
    try {
      const contentType = response.headers.get("content-type") || "";
      if (contentType.includes("application/json")) {
        const errBody = (await response.json()) as {
          detail?: string | { message?: string; msg?: string }[];
          message?: string;
          code?: string;
        };
        if (typeof errBody.detail === "string") {
          detail = errBody.detail;
        } else if (Array.isArray(errBody.detail) && errBody.detail.length > 0) {
          detail = errBody.detail
            .map((item) => item.msg || item.message || JSON.stringify(item))
            .join("; ");
        } else if (typeof errBody.message === "string") {
          detail = errBody.message;
        }
        code = errBody.code;
      } else {
        const text = await response.text();
        if (text) detail = text;
      }
    } catch {
      // fall back to generic status detail
    }
    throw new ApiError(response.status, detail, code);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const text = await response.text();
  if (!text) {
    return undefined as T;
  }
  return JSON.parse(text) as T;
}

// ---------------- Auth ----------------
export async function login(payload: LoginRequest): Promise<TokenResponse> {
  return apiFetch<TokenResponse>("/api/v1/auth/login", {
    method: "POST",
    body: JSON.stringify(payload),
    skipAuth: true,
    skipUnauthorizedHandler: true,
  });
}

export async function register(payload: RegisterRequest): Promise<TokenResponse> {
  return apiFetch<TokenResponse>("/api/v1/auth/register", {
    method: "POST",
    body: JSON.stringify(payload),
    skipAuth: true,
    skipUnauthorizedHandler: true,
  });
}

export async function fetchCurrentUser(): Promise<User> {
  return apiFetch<User>("/api/v1/auth/me");
}

// ---------------- Health ----------------
export async function fetchHealth(): Promise<HealthResponse> {
  return apiFetch<HealthResponse>("/health", {
    skipAuth: true,
    skipUnauthorizedHandler: true,
  });
}

// ---------------- Dashboard ----------------
export async function fetchDashboardSummary(): Promise<DashboardSummary> {
  return apiFetch<DashboardSummary>("/api/v1/dashboard/summary");
}

// ---------------- Tickets ----------------
export interface TicketListParams {
  search?: string;
  category?: string;
  priority?: string;
  status?: string;
  sort_by?: string;
  sort_dir?: "asc" | "desc";
}

function normalizeTicketSummary(raw: Record<string, unknown>): TicketSummary {
  const s = raw as unknown as TicketSummary & {
    attachments?: TicketSummary["attachments_json"];
    workflow_status?: string | null;
  };
  return {
    ...s,
    attachments_json: s.attachments_json ?? s.attachments ?? [],
    latest_workflow_status: s.latest_workflow_status ?? s.workflow_status ?? null,
  };
}

function asRecords(value: unknown): Array<Record<string, unknown>> {
  return Array.isArray(value) ? (value as Array<Record<string, unknown>>) : [];
}

function normalizeTicketDetail(raw: Record<string, unknown>): TicketDetail {
  const normalizeCls = (c: Record<string, unknown>): TicketClassification => ({
    ...(c as unknown as TicketClassification),
    suggested_tools_json:
      (c.suggested_tools_json as string[] | undefined) ??
      (c.suggested_tools as string[] | undefined) ??
      [],
    injection_signals_json:
      (c.injection_signals_json as string[] | undefined) ??
      (c.injection_signals as string[] | undefined) ??
      [],
  });

  const classifications = asRecords(raw.classifications).map(normalizeCls);
  const rawCls = raw.classification as Record<string, unknown> | null | undefined;
  const classification = rawCls
    ? normalizeCls(rawCls)
    : classifications[0] ?? null;

  return {
    ticket: normalizeTicketSummary((raw.ticket as Record<string, unknown>) ?? {}),
    classification,
    classifications,
    investigations: asRecords(raw.investigations).map((inv) => ({
      ...(inv as unknown as InvestigationSession),
      confirmed_findings_json:
        (inv.confirmed_findings_json as string[] | undefined) ??
        (inv.confirmed_findings as string[] | undefined) ??
        [],
      probable_causes_json:
        (inv.probable_causes_json as string[] | undefined) ??
        (inv.probable_causes as string[] | undefined) ??
        [],
      unverified_assumptions_json:
        (inv.unverified_assumptions_json as string[] | undefined) ??
        (inv.unverified_assumptions as string[] | undefined) ??
        [],
      recommended_next_steps_json:
        (inv.recommended_next_steps_json as string[] | undefined) ??
        (inv.recommended_next_steps as string[] | undefined) ??
        [],
    })),
    diagnostics: asRecords(raw.diagnostics).map((diag) => ({
      ...(diag as unknown as DiagnosticResult),
      parameters_json:
        (diag.parameters_json as Record<string, unknown> | undefined) ??
        (diag.parameters as Record<string, unknown> | undefined) ??
        {},
      findings_json:
        (diag.findings_json as Record<string, unknown> | undefined) ??
        (diag.findings as Record<string, unknown> | undefined) ??
        {},
      raw_output_json:
        (diag.raw_output_json as Record<string, unknown> | undefined) ??
        (diag.raw_output as Record<string, unknown> | undefined) ??
        {},
    })),
    remediation_proposals: asRecords(raw.remediation_proposals).map((prop) => ({
      ...(prop as unknown as RemediationProposal),
      parameters_json:
        (prop.parameters_json as Record<string, unknown> | undefined) ??
        (prop.parameters as Record<string, unknown> | undefined) ??
        {},
      verification_checks_json:
        (prop.verification_checks_json as string[] | undefined) ??
        (prop.verification_checks as string[] | undefined) ??
        [],
    })),
    approval_requests: asRecords(raw.approval_requests).map((appr) => ({
      ...(appr as unknown as ApprovalRequest),
      parameters_json:
        (appr.parameters_json as Record<string, unknown> | undefined) ??
        (appr.parameters as Record<string, unknown> | undefined) ??
        {},
    })),
    tool_executions: asRecords(raw.tool_executions).map((ex) => ({
      ...(ex as unknown as ToolExecution),
      parameters_json:
        (ex.parameters_json as Record<string, unknown> | undefined) ??
        (ex.parameters as Record<string, unknown> | undefined) ??
        {},
      output_json:
        (ex.output_json as Record<string, unknown> | undefined) ??
        (ex.output as Record<string, unknown> | undefined) ??
        {},
    })),
    messages: asRecords(raw.messages).map((m) => ({
      ...(m as unknown as TicketMessage),
      metadata_json:
        (m.metadata_json as Record<string, unknown> | undefined) ??
        (m.metadata as Record<string, unknown> | undefined) ??
        {},
    })),
    workflow_states: asRecords(raw.workflow_states).map((w) => ({
      ...(w as unknown as AgentWorkflowState),
      next_nodes_json:
        (w.next_nodes_json as string[] | undefined) ??
        (w.next_nodes as string[] | undefined) ??
        [],
      state_snapshot_json:
        (w.state_snapshot_json as Record<string, unknown> | undefined) ??
        (w.stage_history ? { stage_history: w.stage_history } : {}),
    })),
    audit_logs: asRecords(raw.audit_logs).map((log) => ({
      ...(log as unknown as AuditLogItem),
      details_json:
        (log.details_json as Record<string, unknown> | undefined) ??
        (log.details as Record<string, unknown> | undefined) ??
        {},
    })),
  };
}

export async function listTickets(
  params: TicketListParams = {}
): Promise<TicketListResponse> {
  const qs = new URLSearchParams();
  if (params.search?.trim()) qs.set("search", params.search.trim());
  if (params.category && params.category !== "all") qs.set("category", params.category);
  if (params.priority && params.priority !== "all") qs.set("priority", params.priority);
  if (params.status && params.status !== "all") qs.set("status", params.status);
  if (params.sort_by) qs.set("sort_by", params.sort_by);
  if (params.sort_dir) qs.set("sort_dir", params.sort_dir);

  const query = qs.toString();
  const res = await apiFetch<TicketListResponse | TicketSummary[]>(
    `/api/v1/tickets${query ? `?${query}` : ""}`
  );
  if (Array.isArray(res)) {
    return {
      items: res.map((r) => normalizeTicketSummary(r as unknown as Record<string, unknown>)),
      total: res.length,
    };
  }
  return {
    items: (res.items ?? []).map((r) =>
      normalizeTicketSummary(r as unknown as Record<string, unknown>)
    ),
    total: res.total,
  };
}

export async function createTicket(
  payload: TicketCreateRequest
): Promise<TicketDetail | TicketSummary> {
  const res = await apiFetch<Record<string, unknown>>("/api/v1/tickets", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  if ("ticket" in res) {
    return normalizeTicketDetail(res);
  }
  return normalizeTicketSummary(res);
}

export async function getTicketDetail(ticketId: string): Promise<TicketDetail> {
  const res = await apiFetch<Record<string, unknown>>(
    `/api/v1/tickets/${encodeURIComponent(ticketId)}`
  );
  return normalizeTicketDetail(res);
}

export async function investigateTicket(ticketId: string): Promise<TicketDetail> {
  const res = await apiFetch<Record<string, unknown>>(
    `/api/v1/tickets/${encodeURIComponent(ticketId)}/investigate`,
    { method: "POST" }
  );
  return normalizeTicketDetail(res);
}

export async function postTicketMessage(
  ticketId: string,
  body: string,
  isInternal = false
): Promise<TicketMessage> {
  return apiFetch<TicketMessage>(
    `/api/v1/tickets/${encodeURIComponent(ticketId)}/messages`,
    {
      method: "POST",
      body: JSON.stringify({ body, is_internal: isInternal }),
    }
  );
}

export async function reopenTicket(
  ticketId: string,
  reason: string
): Promise<TicketDetail | TicketSummary> {
  return apiFetch<TicketDetail | TicketSummary>(
    `/api/v1/tickets/${encodeURIComponent(ticketId)}/reopen`,
    {
      method: "POST",
      body: JSON.stringify({ reason }),
    }
  );
}

export async function confirmTicketResolution(
  ticketId: string,
  resolved: boolean,
  comment = ""
): Promise<TicketDetail | TicketSummary> {
  return apiFetch<TicketDetail | TicketSummary>(
    `/api/v1/tickets/${encodeURIComponent(ticketId)}/confirm-resolution`,
    {
      method: "POST",
      body: JSON.stringify({ resolved, comment }),
    }
  );
}

export async function uploadAttachment(
  ticketId: string,
  file: File
): Promise<{ filename: string; size_bytes?: number; attachments?: unknown[] }> {
  const formData = new FormData();
  formData.append("file", file);
  return apiFetch(`/api/v1/tickets/${encodeURIComponent(ticketId)}/attachments`, {
    method: "POST",
    body: formData,
  });
}

// ---------------- Tools & Diagnostics ----------------
export async function listTools(): Promise<ToolSpec[]> {
  const res = await apiFetch<ToolSpec[] | { items: ToolSpec[] }>("/api/v1/tools");
  return Array.isArray(res) ? res : res.items ?? [];
}

export async function runDiagnosticTool(
  ticketId: string,
  toolName: string,
  parameters: Record<string, unknown>
): Promise<DiagnosticResult> {
  return apiFetch<DiagnosticResult>(
    `/api/v1/tickets/${encodeURIComponent(ticketId)}/diagnostics/${encodeURIComponent(toolName)}`,
    {
      method: "POST",
      body: JSON.stringify({ parameters }),
    }
  );
}

// ---------------- Approvals ----------------
export async function listApprovals(status?: string): Promise<ApprovalListResponse> {
  const qs = status && status !== "all" ? `?status=${encodeURIComponent(status)}` : "";
  const res = await apiFetch<ApprovalListResponse | ApprovalRequest[]>(
    `/api/v1/approvals${qs}`
  );
  if (Array.isArray(res)) {
    return { items: res, total: res.length };
  }
  return res;
}

export async function submitApprovalDecision(
  approvalId: string,
  payload: ApprovalDecisionRequest
): Promise<ApprovalDecisionResponse> {
  return apiFetch<ApprovalDecisionResponse>(
    `/api/v1/approvals/${encodeURIComponent(approvalId)}/decision`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

// ---------------- Audit ----------------
export interface AuditQueryParams {
  ticket_id?: string;
  event_type?: string;
  limit?: number;
}

export async function listAuditLogs(
  params: AuditQueryParams = {}
): Promise<AuditLogListResponse> {
  const qs = new URLSearchParams();
  if (params.ticket_id?.trim()) qs.set("ticket_id", params.ticket_id.trim());
  if (params.event_type && params.event_type !== "all") {
    qs.set("event_type", params.event_type);
  }
  if (params.limit) qs.set("limit", String(params.limit));
  const query = qs.toString();
  const res = await apiFetch<AuditLogListResponse>(
    `/api/v1/audit${query ? `?${query}` : ""}`
  );
  if (Array.isArray(res)) {
    return { items: res, total: res.length };
  }
  return res;
}

// ---------------- Chat ----------------
export async function sendChatMessage(payload: ChatRequest): Promise<ChatResponse> {
  return apiFetch<ChatResponse>("/api/v1/chat", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

// ---------------- Admin Policy, Users, Sim Infra ----------------
export async function getAdminPolicy(): Promise<PolicyConfig> {
  return apiFetch<PolicyConfig>("/api/v1/admin/policy");
}

export async function updateAdminPolicy(
  updates: Partial<PolicyConfig>
): Promise<PolicyConfig> {
  return apiFetch<PolicyConfig>("/api/v1/admin/policy", {
    method: "PUT",
    body: JSON.stringify(updates),
  });
}

export async function listAdminUsers(): Promise<User[]> {
  const res = await apiFetch<User[] | { items: User[] }>("/api/v1/admin/users");
  return Array.isArray(res) ? res : res.items ?? [];
}

export async function updateUserRole(
  userId: string,
  role: RoleName
): Promise<User> {
  return apiFetch<User>(
    `/api/v1/admin/users/${encodeURIComponent(userId)}/role`,
    {
      method: "PATCH",
      body: JSON.stringify({ role }),
    }
  );
}

export async function getSimulatedInfra(): Promise<SimInfraState> {
  return apiFetch<SimInfraState>("/api/v1/admin/infra");
}
