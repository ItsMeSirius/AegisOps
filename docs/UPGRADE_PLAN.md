# Enterprise Autonomous AI IT Support & Incident Management System — Inspection & Upgrade Plan

## 1. Existing Prototype Inspection

### 1.1 Structure & Stack
- **CLI Entrypoint:** `main.py` (Typer + Rich console UI) with subcommands `incident`, `change-request`, `audit`, `monitor`, `patch`, and `status`.
- **Configuration & Schemas:** `config/settings.py` (`pydantic-settings`), `models/schemas.py` (`ITTask`, `TaskResult`, `SystemInfo`, `SystemMetrics`, `Alert`, `ChangeRequest`, `RemediationPlan`, `RemediationStep`).
- **Orchestration (`graphs/`, `workflows/`):** `ITWorkflowOrchestrator` (`workflows/orchestrator.py`) dispatches tasks to three LangGraph `StateGraph`s: `IncidentResponseGraph`, `ChangeManagementGraph`, and `ContinuousMonitoringGraph`, using `MemorySaver()` (in-memory only).
- **LLM Layer (`utils/watsonx_llm.py`):** Currently defaults to `LLMProvider.OLLAMA` (`llama3.2` at `http://localhost:11434`) with fallback support for IBM watsonx.ai.
- **CrewAI Usage (`agents/`, `graphs/_agent_runner.py`):** Defines 5 CrewAI persona wrappers (`IncidentResponderAgent`, `ChangeManagerAgent`, `ComplianceAuditorAgent`, `InfrastructureMonitorAgent`, `PatchManagerAgent` inheriting `BaseITAgent`). LangGraph nodes invoke `Crew.kickoff()` via `graphs/_agent_runner.py` with `tools=[]` and a 3-tier fallback (`crewai` -> direct `llm.invoke` -> heuristic).
- **Tools (`tools/`):** `SSHTool`, `SNMPTool`, `APITool`, `SystemTool`, `ComplianceTool`, `NotificationTool`. Several legacy `@tool` methods (e.g., `ssh_execute_command`, `system_run_script`) accept raw commands/scripts without allowlist/policy enforcement.
- **Ticket & Response Logic:** `IncidentResponseGraph` runs regex keyword heuristics + unstructured LLM text, generates a generic 3-step `RemediationPlan`, pauses on P1/P2 with `interrupt_before=["human_approval"]` using only a mutable `approval_status` string, and `verify_resolution` checks only whether execution log entries say `"executed"`.

### 1.2 Preserve vs. Replace / Upgrade
- **Preserve:** Useful Pydantic enums/models patterns (`models/schemas.py`), `structlog` structured logging pattern (`utils/logger.py`), existing CLI entrypoint & tests compatibility (upgraded off Ollama default cleanly).
- **Remove / Replace:** Remove default dependency on local Ollama (`OllamaLLM`); omit heavyweight per-node CrewAI wrapper overhead in the new web support & incident pipeline (keep LangGraph directly orchestrating structured Gemini calls + validated tool invocations).
- **Critical Gaps Addressed in Upgrade:**
  1. Cloud **Google Gemini API** integration via `google-genai` SDK (`GEMINI_API_KEY`, `GEMINI_MODEL`), strict Pydantic structured JSON outputs, retry/timeout/fallback handling, and provider interface decoupling.
  2. **PostgreSQL + SQLAlchemy + Alembic** normalized persistence across all 14 required tables (with Redis coordination & safe dev fallback only when configured for local tests).
  3. **FastAPI REST API** with JWT auth, 3-role RBAC (`Employee`, `IT Support Engineer`, `Administrator`), rate limiting, safe file upload handling, and prompt-injection defense.
  4. **Controlled Tool Layer & Policy Engine:** Strictly allowlisted, schema-validated Network, System, Account, and Application diagnostic tools + clearly labeled `[SIMULATED]` remediation adapters; policy-driven Category 1 (auto-permitted low-risk) vs. Category 2 (mandatory human approval).
  5. **Cryptographically/Parameter-Bound Human Approval System:** Parameter integrity hashes, expiration timestamps, single-use replay prevention, independent backend re-validation, approver RBAC checks, and full decision/execution audit trail.
  6. **15-Node Stateful LangGraph Agent Workflow:** Persistent DB workflow state checkpoints, multi-step diagnostic investigation, separation of confirmed findings / probable causes / unverified assumptions, conditional routing, post-execution diagnostic re-verification before resolution.
  7. **React + TypeScript + Tailwind + shadcn/ui-pattern + Recharts Frontend:** Enterprise ITSM interface (Dashboard, Tickets, AI Investigation Workspace, Approval Centre, Chronological Audit Log, Authorized Support Chat).
  8. **Deployment & Testing:** Dockerfiles, Docker Compose (`backend`, `frontend`, `postgres`, `redis`), Render/Railway + Vercel configs, `.env.example`, and full security/workflow automated tests.

## 2. Target Monorepo Layout

```text
enterprise-it-agent/
├── backend/
│   ├── alembic.ini
│   ├── alembic/                      # DB schema migrations
│   ├── requirements.txt
│   ├── Dockerfile
│   └── app/
│       ├── main.py                   # FastAPI application entrypoint
│       ├── core/                     # config, security (JWT/RBAC), rate limit, audit/logging
│       ├── db/                       # SQLAlchemy base, engine/session, 14 ORM models, seed
│       ├── llm/                      # Provider abstraction + Google Gemini (google-genai)
│       ├── tools/                    # Validated diagnostic + remediation registry & adapters
│       ├── services/                 # Policy engine, prompt guard, approval validation, ticket service
│       ├── agent/                    # 15-node LangGraph workflow, state, schemas, chat agent
│       ├── schemas/                  # FastAPI request/response Pydantic schemas
│       └── api/routes/               # auth, tickets, workflows, approvals, dashboard, audit, chat, admin, health
├── frontend/
│   ├── package.json
│   ├── vite.config.ts
│   ├── tailwind.config.ts
│   ├── Dockerfile
│   ├── nginx.conf
│   ├── vercel.json
│   └── src/                          # React + TypeScript + Tailwind + Recharts + UI components
├── docker-compose.yml
├── .env.example
└── docs/
    └── UPGRADE_PLAN.md
```

## 3. Execution Phases
- **Phase 2:** `backend/` core config, `google-genai` Gemini provider abstraction, JWT/RBAC security, SQLAlchemy 14-table normalized schema, Alembic setup, seed data.
- **Phase 3–6:** Prompt-injection guard, policy engine, validated diagnostic & remediation tool registry (`[SIMULATED]` adapters), parameter-bound approval validation engine, 15-node stateful LangGraph workflow + post-execution verification, FastAPI REST endpoints + root LLM/CLI alignment off Ollama.
- **Phase 7:** React + TypeScript + Tailwind + Recharts Enterprise ITSM Dashboard, Ticket Management, Investigation Workspace, Approval Centre, Audit Timeline, Support Chat.
- **Phase 8:** Docker/Compose & cloud deployment manifests, full backend pytest suite + frontend TypeScript/Vite build verification + end-to-end API smoke test.
