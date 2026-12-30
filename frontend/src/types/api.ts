export type RoleName = "employee" | "it_support_engineer" | "administrator";

export type TicketPriority = "P1" | "P2" | "P3" | "P4";
export type TicketUrgency = "low" | "medium" | "high" | "critical";
export type TicketSeverity = "low" | "medium" | "high" | "critical";

export interface LoginRequest {
  email: string;
  password: string;
}

export interface RegisterRequest {
  email: string;
  password: string;
  full_name: string;
  department?: string;
}

export interface User {
  id: string;
  email: string;
  full_name: string;
  department: string;
  role: RoleName;
  is_active: boolean;
  last_login_at?: string | null;
  created_at?: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in?: number;
  user: User;
}

export interface TicketAttachment {
  filename: string;
  stored_filename?: string;
  content_type?: string;
  size_bytes?: number;
  uploaded_by?: string;
  uploaded_at?: string;
  url?: string;
}

export interface TicketSummary {
  id: string;
  ticket_number: string;
  subject: string;
  description: string;
  category: string;
  affected_system: string;
  urgency: string;
  priority: string;
  severity: string;
  status: string;
  created_by_id: string;
  created_by_email?: string | null;
  created_by_name?: string | null;
  assigned_to_id?: string | null;
  assigned_to_email?: string | null;
  assigned_to_name?: string | null;
  attachments_json?: TicketAttachment[];
  resolution_summary?: string | null;
  verification_outcome?: string | null;
  reopen_count: number;
  ai_investigation_status?: string | null;
  latest_workflow_status?: string | null;
  created_at: string;
  updated_at: string;
  resolved_at?: string | null;
}

export interface TicketListResponse {
  items: TicketSummary[];
  total: number;
}

export interface TicketCreateRequest {
  subject: string;
  description: string;
  category: string;
  affected_system: string;
  urgency: TicketUrgency;
  auto_investigate?: boolean;
}

export interface TicketClassification {
  id: string;
  ticket_id: string;
  predicted_category: string;
  predicted_priority: string;
  predicted_severity: string;
  confidence: number;
  rationale: string;
  suggested_tools_json: string[];
  prompt_injection_detected: boolean;
  injection_signals_json: string[];
  llm_provider: string;
  llm_model: string;
  is_fallback: boolean;
  latency_ms?: number | null;
  created_at: string;
}

export interface InvestigationSession {
  id: string;
  ticket_id: string;
  workflow_id?: string | null;
  status: string;
  summary: string;
  confirmed_findings_json: string[];
  probable_causes_json: string[];
  unverified_assumptions_json: string[];
  recommended_next_steps_json: string[];
  confidence: number;
  llm_provider: string;
  llm_model: string;
  is_fallback: boolean;
  started_at: string;
  completed_at?: string | null;
}

export interface DiagnosticResult {
  id: string;
  ticket_id: string;
  investigation_session_id?: string | null;
  tool_name: string;
  target_system: string;
  phase: string;
  parameters_json: Record<string, unknown>;
  status: string;
  findings_json: Record<string, unknown>;
  raw_output_json: Record<string, unknown>;
  is_simulated: boolean;
  duration_ms?: number | null;
  executed_at: string;
}

export interface RemediationProposal {
  id: string;
  ticket_id: string;
  investigation_session_id?: string | null;
  title: string;
  description: string;
  tool_name: string;
  target_system: string;
  parameters_json: Record<string, unknown>;
  parameters_hash: string;
  risk_level: string;
  execution_category: string;
  requires_approval: boolean;
  policy_reason: string;
  rollback_plan: string;
  verification_checks_json: string[];
  status: string;
  created_at: string;
  updated_at: string;
}

export interface ApprovalDecision {
  id: string;
  approval_request_id: string;
  decided_by_id: string;
  decided_by_email?: string | null;
  decided_by_name?: string | null;
  decision: "approved" | "rejected" | "modification_requested" | string;
  comment: string;
  verified_parameters_hash: string;
  decided_at: string;
}

export interface ApprovalRequest {
  id: string;
  ticket_id: string;
  ticket_number?: string | null;
  ticket_subject?: string | null;
  proposal_id: string;
  requested_by_id?: string | null;
  action_name: string;
  target_system: string;
  parameters_json: Record<string, unknown>;
  parameters_hash: string;
  nonce?: string;
  risk_level: string;
  policy_reason: string;
  ai_reasoning?: string | null;
  status: string;
  expires_at: string;
  consumed_at?: string | null;
  created_at: string;
  decisions?: ApprovalDecision[];
}

export interface ApprovalListResponse {
  items: ApprovalRequest[];
  total: number;
}

export interface ApprovalDecisionRequest {
  decision: "approved" | "rejected" | "modification_requested";
  comment: string;
  modified_parameters?: Record<string, unknown>;
}

export interface ApprovalDecisionResponse {
  approval: ApprovalRequest;
  execution?: ToolExecution | null;
  workflow_status?: string | null;
  verification_outcome?: string | null;
  message?: string;
}

export interface ToolExecution {
  id: string;
  ticket_id: string;
  proposal_id?: string | null;
  approval_request_id?: string | null;
  executed_by_id?: string | null;
  tool_name: string;
  execution_category: string;
  parameters_json: Record<string, unknown>;
  parameters_hash: string;
  status: string;
  output_json: Record<string, unknown>;
  error_message?: string | null;
  is_simulated: boolean;
  duration_ms?: number | null;
  executed_at: string;
}

export interface AuditLogItem {
  id: string;
  event_type: string;
  actor_id?: string | null;
  actor_email?: string | null;
  actor_role?: string | null;
  resource_type: string;
  resource_id?: string | null;
  ticket_id?: string | null;
  action: string;
  outcome: string;
  ip_address?: string | null;
  details_json: Record<string, unknown>;
  created_at: string;
}

export interface AuditLogListResponse {
  items: AuditLogItem[];
  total: number;
}

export interface TicketMessage {
  id: string;
  ticket_id: string;
  sender_id?: string | null;
  sender_email?: string | null;
  sender_name?: string | null;
  sender_type: string;
  message_type: string;
  body: string;
  is_internal: boolean;
  metadata_json: Record<string, unknown>;
  created_at: string;
}

export interface AgentWorkflowState {
  id: string;
  workflow_id: string;
  ticket_id: string;
  thread_id: string;
  current_node: string;
  next_nodes_json: string[];
  status: string;
  state_snapshot_json: Record<string, unknown>;
  pending_approval_id?: string | null;
  retry_count: number;
  last_error?: string | null;
  created_at: string;
  updated_at: string;
}

export interface TicketDetail {
  ticket: TicketSummary;
  classification?: TicketClassification | null;
  classifications?: TicketClassification[];
  investigations: InvestigationSession[];
  diagnostics: DiagnosticResult[];
  remediation_proposals: RemediationProposal[];
  approval_requests: ApprovalRequest[];
  tool_executions: ToolExecution[];
  messages: TicketMessage[];
  workflow_states: AgentWorkflowState[];
  audit_logs: AuditLogItem[];
}

export interface DistributionBucket {
  name: string;
  count: number;
}

export interface DashboardSummary {
  total_tickets: number;
  open_tickets: number;
  resolved_tickets: number;
  pending_approvals: number;
  critical_incidents: number;
  avg_resolution_minutes: number | null;
  ai_assisted_resolution_rate: number;
  priority_distribution: DistributionBucket[] | Record<string, number>;
  category_distribution: DistributionBucket[] | Record<string, number>;
  status_distribution: DistributionBucket[] | Record<string, number>;
  recent_incidents: TicketSummary[];
}

export interface ToolSpec {
  name: string;
  domain: "network" | "system" | "account" | "application" | "remediation" | string;
  description: string;
  execution_category: string;
  risk_level: string;
  is_read_only?: boolean;
  is_simulated: boolean;
  parameters_schema?: Record<string, unknown>;
}

export interface PolicyConfig {
  approval_expiry_minutes: number;
  max_retries: number;
  confidence_threshold: number;
  auto_remediate_low_risk: boolean;
  require_post_remediation_verification?: boolean;
  category_1_auto_tools: string[];
  category_2_approval_tools: string[];
  high_risk_roles_required?: string[];
  critical_risk_roles_required?: string[];
}

export interface SimServiceState {
  status: string;
  pid?: number | null;
  port?: number;
  error_rate_pct?: number;
  http_status?: number;
  active_connections?: number;
  max_connections?: number;
  active_tunnels?: number;
}

export interface SimHostState {
  hostname: string;
  ip: string;
  os: string;
  role: string;
  status: string;
  cpu_pct: number;
  memory_pct: number;
  disk_pct: number;
  temp_logs_gb?: number;
  latency_ms: number;
  packet_loss_pct: number;
  dns_ok: boolean;
  ssl_days_remaining?: number;
  open_ports?: number[];
  quarantined?: boolean;
  services: Record<string, SimServiceState>;
  recent_logs: string[];
}

export interface SimAccountState {
  username: string;
  status: string;
  locked: boolean;
  failed_attempts: number;
  mfa_enrolled: boolean;
  mfa_sync_error: boolean;
  password_expired: boolean;
  directory_host: string;
}

export interface SimInfraState {
  hosts: Record<string, SimHostState>;
  accounts: Record<string, SimAccountState>;
}

export interface ChatRequest {
  message: string;
  ticket_id?: string | null;
}

export interface ChatResponse {
  reply: string;
  referenced_ticket_numbers: string[];
  suggested_followups: string[];
  is_fallback: boolean;
  provider: string;
  model: string;
}

export interface HealthResponse {
  status: string;
  database?: string;
  redis?: string;
  gemini_configured?: boolean;
  environment?: string;
}
