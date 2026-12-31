# Kestrel Softwares — Enterprise Autonomous AI IT Support & Incident Management System

[![Live Demo](https://img.shields.io/badge/Live%20Demo-kestrel--softwares.vercel.app-111111?style=for-the-badge)](https://kestrel-softwares.vercel.app/)
[![CI](https://github.com/ItsMeSirius/Kestrel-Softwares/actions/workflows/ci.yml/badge.svg)](https://github.com/ItsMeSirius/Kestrel-Softwares/actions/workflows/ci.yml)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-15--Node%20Workflow-111111)](https://langchain-ai.github.io/langgraph/)
[![React 18](https://img.shields.io/badge/React-18%20%2B%20TypeScript-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

[![Kestrel Softwares Landing Page Preview](docs/landing-preview.png)](https://kestrel-softwares.vercel.app/)

A full-stack, production-oriented **AI-Powered IT Support and Incident Management System** built on **FastAPI**, **LangGraph (15-node stateful workflow)**, **Google Gemini API (`google-genai`)**, **PostgreSQL + Alembic**, **Redis**, and **React + TypeScript + Tailwind CSS + Recharts**.

> Transformed from the original local Ollama/CrewAI CLI prototype into a cloud-deployable, role-based web platform with controlled tool execution, prompt-injection safeguards, parameter-bound human approvals, and post-execution verification. *(The original CLI entrypoint in `main.py` remains preserved and backward-compatible for CLI workflows.)*

---

## Table of Contents

1. [Architecture](#architecture)
2. [Technologies Used](#technologies-used)
3. [Project Structure](#project-structure)
4. [Implemented Features](#implemented-features)
5. [Simulated Adapters vs. Real Enterprise Integrations](#simulated-adapters-vs-real-enterprise-integrations)
6. [Environment Variables](#environment-variables)
7. [Running Locally](#running-locally)
8. [Deployment Guide](#deployment-guide)
9. [Running Automated Tests](#running-automated-tests)
10. [Known Limitations & Future Improvements](#known-limitations--future-improvements)

---

## Architecture

```text
┌────────────────────────────────────────────────────────────────────────────┐
│                  React + TypeScript + Tailwind + Recharts                  │
│   Dashboard │ Tickets │ AI Investigation │ Approval Centre │ Audit │ Chat  │
└────────────────────────────────────┬───────────────────────────────────────┘
                                     │ HTTPS / REST + Bearer JWT
┌────────────────────────────────────▼───────────────────────────────────────┐
│                         FastAPI REST API (backend/app)                     │
│   Auth (JWT + bcrypt) │ RBAC Guards │ Rate Limiter │ Sanitized Errors      │
└──┬───────────────────────┬──────────────────────────────────────────────┬──┘
   │                       │                                              │
   ▼                       ▼                                              ▼
┌────────────────┐  ┌─────────────────────────────────────┐    ┌─────────────┐
│ PromptGuard    │  │  15-Node LangGraph Workflow Engine   │    │ SupportChat │
│ & Input Val.   │  │  (Persistent AgentWorkflowState)     │    │ Agent (RBAC)│
└───────┬────────┘  └──┬───────────────────┬──────────────┘    └──────┬──────┘
        │              │                   │                          │
        │              ▼                   ▼                          │
        │     ┌─────────────────┐  ┌────────────────────┐             │
        └────▶│ GeminiProvider  │  │ Deterministic      │◀────────────┘
              │ (google-genai)  │  │ PolicyEngine &     │
              │ Structured JSON │  │ ApprovalService    │
              │ + Safe Fallback │  │ (SHA-256 Binding)  │
              └─────────────────┘  └─────────┬──────────┘
                                             │
                                             ▼
                                   ┌────────────────────┐
                                   │ ToolRegistry       │
                                   │ (20 Allowlisted    │
                                   │ [SIMULATED] Tools) │
                                   └─────────┬──────────┘
                                             │
        ┌────────────────────────────────────┼────────────────────────────────┐
        ▼                                    ▼                                ▼
┌───────────────┐                   ┌────────────────┐               ┌────────────────┐
│ PostgreSQL 16 │                   │ Alembic        │               │ Redis 7        │
│ (14 Tables)   │                   │ Migrations     │               │ Rate Limiting  │
└───────────────┘                   └────────────────┘               └────────────────┘
```

### 15-Node LangGraph Incident Workflow

Every submitted ticket traverses an explicit stateful workflow persisted in `agent_workflow_states`:

1. `ticket_intake` — Scans untrusted fields (`PromptGuard`) and records intake audit trail.
2. `ticket_classification` — Invokes Gemini structured JSON (`TicketClassificationAI`, with deterministic fallback).
3. `information_gathering` — Collects attachments, messages, and follow-up clarification questions.
4. `diagnostic_planning` — Selects allowlisted diagnostic tools appropriate for the ticket category/target.
5. `tool_execution` — Executes read-only Category 1 diagnostics (`DiagnosticResult`).
6. `result_analysis` — Correlates telemetry anomalies without fabricating findings.
7. `root_cause_identification` — Separates **Confirmed Findings**, **Probable Causes**, and **Unverified Assumptions**.
8. `remediation_planning` — Generates structured remediation steps, rollback plan, and SHA-256 parameter hash.
9. `risk_assessment` — Evaluates deterministic `PolicyEngine` rules (never relies on the LLM for safety decisions).
10. `human_approval` — Pauses workflow via `interrupt_before` when Category 2 approval is needed (`paused_for_approval`).
11. `approval_validation` — Independently validates approver RBAC, TTL expiry, single-use nonce, hash integrity, and policy.
12. `remediation_execution` — Executes approved action once (`ToolExecution`).
13. `post_execution_verification` — Re-runs diagnostic checks and compares pre/post state (`resolved`, `partially_resolved`, `failed`, `requires_further_investigation`, `awaiting_user_confirmation`).
14. `ticket_resolution` — Updates ticket resolution & verification status cleanly.
15. `user_notification` — Records resolution/escalation message and final audit events.

---

## Technologies Used

- **Backend:** Python 3.12, FastAPI, Pydantic v2, `pydantic-settings`, SQLAlchemy 2.0, Alembic, LangGraph, `google-genai` (Google Gemini SDK), PyJWT, `bcrypt`, `structlog`, `redis`, `psycopg[binary]`, Uvicorn
- **Frontend:** React 18, TypeScript, Vite, Tailwind CSS, Radix UI (`@radix-ui/*` / shadcn/ui patterns), Recharts, Lucide Icons
- **Infrastructure & Deployment:** Docker, Docker Compose, Nginx, PostgreSQL 16, Redis 7, Render Blueprint (`render.yaml`), Vercel (`frontend/vercel.json`)
- **Testing:** `pytest`, FastAPI `TestClient`

---

## Project Structure

```text
Kestrel-Softwares/
├── backend/
│   ├── alembic.ini
│   ├── alembic/
│   │   ├── env.py
│   │   └── versions/0001_initial_schema.py
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── render.yaml
│   ├── tests/                       # Security, RBAC, approval, workflow & E2E tests
│   └── app/
│       ├── main.py                  # FastAPI entrypoint, CORS, lifespan, error masking
│       ├── core/                    # config, JWT/bcrypt/SHA-256 security, structlog redaction, rate limiter
│       ├── db/                      # SQLAlchemy base, session, 14 ORM models, idempotent seed
│       ├── llm/                     # BaseLLMProvider abstraction & GeminiProvider (google-genai)
│       ├── tools/                   # Strict input schemas, [SIMULATED] adapters, ToolRegistry
│       ├── services/                # audit_service, prompt_guard, policy, approval_service, ticket_service
│       ├── agent/                   # 15-node LangGraph workflow, state, Gemini schemas, SupportChatAgent
│       ├── schemas/                 # FastAPI Pydantic request/response schemas
│       └── api/routes/              # auth, tickets, approvals, dashboard, audit, tools, chat, admin, health
├── frontend/
│   ├── Dockerfile
│   ├── nginx.conf
│   ├── vercel.json
│   ├── package.json
│   └── src/
│       ├── types/api.ts
│       ├── lib/                     # api client, utils, constants
│       ├── components/              # Layout shell, status badges, UI primitives
│       └── pages/                   # Login, Dashboard, Tickets, TicketDetail, Approvals, AuditLogs, Chat, Admin
├── docker-compose.yml
├── render.yaml
├── .env.example
└── (legacy CLI preserved: main.py, agents/, config/, graphs/, models/, tools/, utils/, workflows/, tests/)
```

---

## Implemented Features

- **Role-Based Access Control (RBAC):** `employee`, `it_support_engineer`, `administrator` enforced at every backend FastAPI route using JWT (`Authorization: Bearer`) and active-user DB lookup.
- **IT Support Ticket Portal:** Submit tickets across all 10 IT categories, upload safe attachments, search/filter/sort queue, reopen resolved tickets, confirm resolution, and collaborate in threaded ticket conversations.
- **Google Gemini Structured AI:** `GeminiProvider` (`google-genai`) enforces Pydantic JSON schemas with retries, timeouts, and honest fallback reporting (`is_fallback=True`) if `GEMINI_API_KEY` is unset or rate-limited.
- **14 Normalized Database Tables:** `roles`, `users`, `tickets`, `ticket_messages`, `ticket_classifications`, `investigation_sessions`, `diagnostic_results`, `remediation_proposals`, `approval_requests`, `approval_decisions`, `tool_executions`, `audit_logs`, `agent_workflow_states`, and `system_configuration`.
- **Category 1 vs. Category 2 Policy & Approval Security:**
  - Read-only diagnostics and safe cache clearing (`clear_stale_cache`) run under Category 1 policy controls.
  - Sensitive actions (`restart_service`, `clear_temp_logs`, `unlock_user_account`, `reset_mfa_session`, `failover_service_node`, `quarantine_host`, `rotate_service_secret`, `apply_config_patch`) require explicit human approval.
  - Approvals bind via SHA-256 `parameters_hash` over `{ticket_id, tool_name, parameters}`, enforce expiration TTL (`expires_at`), single-use `nonce` / atomic `consumed_at` replay prevention, reject Employee/AI self-approvals, and validate all checks independently before execution.
- **Prompt Injection & Input Security:** Untrusted ticket descriptions, logs, and uploads are scanned (`PromptGuard`) and isolated inside `<untrusted_*>` delimiters; tool schemas (`extra="forbid"`) reject shell metacharacters, SQL injection, and path traversal.
- **Enterprise Dashboard & Audit Trail:** Real database-backed KPIs, Recharts priority/category charts, approval review desk, chronological audit log viewer, and RBAC-scoped AI Support Chat.

---

## Simulated Adapters vs. Real Enterprise Integrations

To remain completely safe and demonstrable without live production servers, `backend/app/tools/adapters.py` uses **`SimulatedInfraAdapter`** backed by the `sim_infra_state` configuration record in PostgreSQL (`web01.prod`, `db01.prod`, `auth01.prod`, `app-api-01`, `mail01.prod`, `vpn-gw01`).

- Every simulated diagnostic and remediation tool explicitly sets `is_simulated: true` and `"data_source": "simulated_infrastructure_adapter"` in both database records and the UI (`[SIMULATED]` badges).
- Simulated remediations realistically mutate `sim_infra_state` so post-execution verification genuinely observes recovery (or persistent failure when `simulate_restart_failure: true` is configured).

### How to Replace With Real Integrations
Each `ToolSpec.handler` in `backend/app/tools/registry.py` follows a strict Pydantic input contract and returns a normalized dictionary. Replace individual handlers in `adapters.py` without changing LangGraph, FastAPI, or approval logic:
- **Network / Health checks (`network_ping`, `dns_lookup`, `check_port`, `http_health_check`):** Wire to real internal probe agents, Prometheus Blackbox Exporter, or Kubernetes service readiness endpoints.
- **Host & Service management (`get_host_metrics`, `check_service_status`, `restart_service`, `clear_temp_logs`):** Connect via Ansible Tower/AWX webhooks, AWS SSM Run Command, or Kubernetes API clients scoped to approved namespaces.
- **Identity (`get_account_status`, `check_mfa_status`, `unlock_user_account`, `reset_mfa_session`):** Swap to Okta Management API or Microsoft Graph API with scoped service-principal tokens.

---

## Environment Variables

Copy `.env.example` to `.env` (never commit real secrets). Core variables:

| Variable | Description | Example / Default |
|---|---|---|
| `GEMINI_API_KEY` | Google Gemini API key (leave empty to exercise deterministic fallback) | `your-gemini-api-key-here` |
| `GEMINI_MODEL` | Google Gemini model ID | `gemini-3.5-flash-lite` |
| `DATABASE_URL` | PostgreSQL DSN (or SQLite for quick local runs) | `postgresql+psycopg://itsm:itsm_dev_password@localhost:5432/enterprise_it_support` |
| `REDIS_URL` | Redis URL for distributed rate limiting (falls back to memory cleanly if absent) | `redis://localhost:6379/0` |
| `JWT_SECRET_KEY` | Secret key signing JWTs (use >=32 random bytes in production) | `change-this-in-production...` |
| `CORS_ORIGINS` | Allowed frontend origins (CSV or JSON array) | `http://localhost:5173,http://localhost:3000` |
| `APPROVAL_EXPIRY_MINUTES` | Approval request TTL before automatic expiry | `30` |
| `RATE_LIMIT_REQUESTS_PER_MINUTE` | API requests allowed per IP/window | `120` |
| `VITE_API_URL` | Frontend API origin (blank `""` for Vite proxy/Docker Nginx; backend URL for Vercel) | `""` |

---

## Running Locally

### 1. Backend (SQLite quickstart or local PostgreSQL)

```powershell
# From repository root (using existing .venv or creating Python 3.11+ venv)
cd backend
..\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Optional: set GEMINI_API_KEY in .env (works in fallback mode even without a key)
# Run database migrations
..\.venv\Scripts\python.exe -m alembic upgrade head

# Start FastAPI server on http://localhost:8000
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

### 2. Frontend

```powershell
cd frontend
npm install
npm run dev
# Opens http://localhost:5173 (proxies /api and /health to http://localhost:8000)
```

### Development Demo Accounts (Auto-seeded on startup)

> **Security Warning:** Only use these seeded demo accounts for local development and evaluation. Change or disable them before internet deployment.

| Role | Email | Password |
|---|---|---|
| **Employee** | `employee@enterprise.local` | `Employee123!` |
| **IT Support Engineer** | `engineer@enterprise.local` | `Engineer123!` |
| **Administrator** | `admin@enterprise.local` | `Admin123!` |

---

## Deployment Guide

### Option A: Full Stack with Docker Compose

```bash
cp .env.example .env
# Edit .env with your real GEMINI_API_KEY and a strong JWT_SECRET_KEY
docker compose up --build -d
```

- Frontend (Nginx + React): `http://localhost:3000`
- Backend API & Swagger UI: `http://localhost:8000/docs`
- PostgreSQL 16 (`postgres:5432`) & Redis 7 (`redis:6379`) run with persistent named volumes and health checks; Alembic migrations execute automatically on backend startup.

### Option B: Cloud Deployment (Render / Railway Backend + Vercel Frontend)

1. **Managed PostgreSQL + FastAPI Backend (Render Blueprint or Railway):**
   - Root `render.yaml` provisions PostgreSQL 16 (`enterprise-it-db`) and the Python web service from `backend/` (`pip install -r requirements.txt`, `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT`, health check `/health`).
   - Set environment variables: `GEMINI_API_KEY`, `GEMINI_MODEL=gemini-3.5-flash-lite`, `DATABASE_URL` (managed Postgres), `JWT_SECRET_KEY`, and `CORS_ORIGINS=https://your-app.vercel.app`.
2. **React Frontend (Vercel):**
   - Import the repo into Vercel with **Root Directory** set to `frontend` (uses `frontend/vercel.json` SPA rewrites).
   - Set Environment Variable `VITE_API_URL=https://your-backend.onrender.com`.
   - Update `CORS_ORIGINS` on the backend with the Vercel domain.

---

## Running Automated Tests

```powershell
# Backend integration, security, RBAC, approval & 15-node workflow tests
cd backend
$env:PYTHONPATH = "."
..\.venv\Scripts\python.exe -m pytest tests -v

# Frontend TypeScript & Vite production build check
cd ..\frontend
npm run build
```

---

## Known Limitations & Recommended Future Improvements

- **Simulated Infrastructure Layer:** Target hosts (`web01.prod`, `db01.prod`, etc.) are software simulations persisted in `sim_infra_state` rather than live SSH/Kubernetes agents.
- **Synchronous Request Workflow Execution:** Ticket classification and investigation currently execute inline during API requests for predictable synchronous UX; for high-concurrency multi-host workloads, offload LangGraph runs onto a Redis/ARQ or Celery background worker queue and stream updates over Server-Sent Events (SSE) or WebSockets.
- **Single-Factor Password Login:** Add SSO / OIDC / SAML integration and WebAuthn MFA for Administrator approvals in production.
- **Local Attachment Storage:** Uploaded files save to `UPLOAD_DIR` disk storage (`backend_uploads` volume); production multi-replica deployments should plug in S3 / GCS object storage.
