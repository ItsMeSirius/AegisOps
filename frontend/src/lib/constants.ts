import type { RoleName } from "@/types/api";

export interface CategoryOption {
  value: string;
  label: string;
}

export const TICKET_CATEGORIES: CategoryOption[] = [
  { value: "network", label: "Network connectivity" },
  { value: "software", label: "Software installation" },
  { value: "hardware", label: "Hardware problems" },
  { value: "account_access", label: "Account and access issues" },
  { value: "password", label: "Password-related issues" },
  { value: "email", label: "Email problems" },
  { value: "server_infrastructure", label: "Server and infrastructure" },
  { value: "database", label: "Database issues" },
  { value: "application", label: "Application errors" },
  { value: "other", label: "Other IT-related problems" },
];

export const CATEGORY_LABEL_MAP: Record<string, string> = {
  ...Object.fromEntries(TICKET_CATEGORIES.map((c) => [c.value, c.label])),
  auth: "Account and access issues",
  general: "Other IT-related problems",
};

export function getCategoryLabel(category?: string | null): string {
  if (!category) return "Other";
  return CATEGORY_LABEL_MAP[category] ?? category.replace(/_/g, " ");
}

export const AFFECTED_SYSTEMS: { value: string; label: string; role: string }[] = [
  { value: "web01.prod", label: "web01.prod (Edge Reverse Proxy)", role: "edge-reverse-proxy" },
  { value: "db01.prod", label: "db01.prod (Primary PostgreSQL)", role: "primary-postgresql" },
  { value: "auth01.prod", label: "auth01.prod (Identity Provider / SSO)", role: "identity-provider-sso" },
  { value: "app-api-01", label: "app-api-01 (Core Application API)", role: "core-application-api" },
  { value: "mail01.prod", label: "mail01.prod (Enterprise Mail Relay)", role: "enterprise-mail-relay" },
  { value: "vpn-gw01", label: "vpn-gw01 (Remote Access VPN Gateway)", role: "remote-access-vpn-gateway" },
  { value: "workstation-corp", label: "workstation-corp (Endpoint / Laptop)", role: "endpoint" },
];

export const TICKET_PRIORITIES = ["P1", "P2", "P3", "P4"] as const;

export const TICKET_STATUSES = [
  "open",
  "investigating",
  "awaiting_approval",
  "awaiting_user_confirmation",
  "reopened",
  "resolved",
  "closed",
  "failed",
] as const;

export const ROLE_LABELS: Record<RoleName, string> = {
  employee: "Employee",
  it_support_engineer: "IT Support Engineer",
  administrator: "Administrator",
};

export function isStaffRole(role?: RoleName | string | null): boolean {
  return role === "it_support_engineer" || role === "administrator";
}

export function isAdminRole(role?: RoleName | string | null): boolean {
  return role === "administrator";
}

export interface WorkflowStageDef {
  id: string;
  order: number;
  label: string;
  shortLabel: string;
  description: string;
}

export const LANGGRAPH_STAGES: WorkflowStageDef[] = [
  { id: "ticket_intake", order: 1, label: "Ticket Intake", shortLabel: "Intake", description: "Prompt-injection scan & untrusted input isolation" },
  { id: "ticket_classification", order: 2, label: "AI Classification", shortLabel: "Classify", description: "Category, priority, severity & confidence scoring" },
  { id: "information_gathering", order: 3, label: "Information Gathering", shortLabel: "Info Gather", description: "Context, comments, attachments & missing-info check" },
  { id: "diagnostic_planning", order: 4, label: "Diagnostic Planning", shortLabel: "Plan Diag", description: "Select allowlisted Category 1 diagnostic tools" },
  { id: "tool_execution", order: 5, label: "Diagnostic Execution", shortLabel: "Run Diag", description: "Execute read-only checks against infrastructure" },
  { id: "result_analysis", order: 6, label: "Result Analysis", shortLabel: "Analyze", description: "Correlate telemetry without fabricating findings" },
  { id: "root_cause_identification", order: 7, label: "Root Cause ID", shortLabel: "Root Cause", description: "Separate confirmed findings, probable causes & assumptions" },
  { id: "remediation_planning", order: 8, label: "Remediation Plan", shortLabel: "Plan Fix", description: "Build remediation proposal with SHA-256 parameter hash" },
  { id: "risk_assessment", order: 9, label: "Policy Risk Gate", shortLabel: "Risk Policy", description: "Deterministic Category 1 vs Category 2 evaluation" },
  { id: "human_approval", order: 10, label: "Human Approval", shortLabel: "Approval", description: "Pause checkpoint awaiting authorized human sign-off" },
  { id: "approval_validation", order: 11, label: "Approval Validation", shortLabel: "Validate", description: "Verify RBAC, expiry, nonce & parameter hash integrity" },
  { id: "remediation_execution", order: 12, label: "Remediation Execution", shortLabel: "Execute", description: "Execute approved remediation with single-use lock" },
  { id: "post_execution_verification", order: 13, label: "Post-Exec Verification", shortLabel: "Verify", description: "Re-run diagnostics to confirm pre/post state recovery" },
  { id: "ticket_resolution", order: 14, label: "Ticket Resolution", shortLabel: "Resolve", description: "Update ticket outcome & persist completion state" },
  { id: "user_notification", order: 15, label: "User Notification", shortLabel: "Notify", description: "Deliver summary notification & close audit trail" },
];

export const STAGE_ALIAS_MAP: Record<string, string> = {
  await_human_approval: "human_approval",
  execute_remediation: "remediation_execution",
  post_execution_verify: "post_execution_verification",
};

export function normalizeStageId(node?: string | null): string {
  if (!node) return "ticket_intake";
  return STAGE_ALIAS_MAP[node] ?? node;
}

export const DEV_DEMO_ACCOUNTS: {
  label: string;
  role: RoleName;
  email: string;
  password: string;
  description: string;
}[] = [
  {
    label: "Employee",
    role: "employee",
    email: "employee@enterprise.local",
    password: "Employee123!",
    description: "Submit & track own tickets, confirm resolution, scoped chat",
  },
  {
    label: "IT Engineer",
    role: "it_support_engineer",
    email: "engineer@enterprise.local",
    password: "Engineer123!",
    description: "Investigate all tickets, run diagnostics, review approvals & audit",
  },
  {
    label: "Administrator",
    role: "administrator",
    email: "admin@enterprise.local",
    password: "Admin123!",
    description: "Full RBAC, critical approvals, policy config & user roles",
  },
];
