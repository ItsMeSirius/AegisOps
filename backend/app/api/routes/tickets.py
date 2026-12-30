"""Ticket lifecycle, investigation trigger, conversation, and attachment endpoints."""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status as http_status,
)
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import CurrentUser, get_client_ip, rate_limit_dependency
from app.api.serializers import (
    serialize_approval,
    serialize_attachments,
    serialize_audit_log,
    serialize_classification,
    serialize_diagnostic,
    serialize_investigation,
    serialize_proposal,
    serialize_ticket_message,
    serialize_ticket_summary,
    serialize_tool_execution,
    serialize_workflow_state,
)
from app.core.config import get_settings
from app.db.base import utc_now
from app.db.models import Ticket, TicketMessage
from app.db.session import get_db
from app.schemas.api import (
    AttachmentUploadResponse,
    TicketConfirmRequest,
    TicketCreate,
    TicketDetailResponse,
    TicketListResponse,
    TicketMessageCreate,
    TicketMessageOut,
    TicketReopenRequest,
    TicketSummaryOut,
)
from app.services.audit_service import record_audit_event
from app.services.ticket_service import (
    TicketAccessDeniedError,
    TicketNotFoundError,
    TicketService,
)

router = APIRouter(
    prefix="/api/v1/tickets",
    tags=["tickets"],
    dependencies=[Depends(rate_limit_dependency)],
)

_SAFE_FILENAME_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _serialize_ticket_detail_bundle(bundle: dict[str, Any]) -> TicketDetailResponse:
    """Map ``TicketService.get_ticket_detail`` output into ``TicketDetailResponse``."""
    classifications = [
        serialize_classification(item) for item in bundle.get("classifications", [])
    ]
    investigations = [
        serialize_investigation(item) for item in bundle.get("investigations", [])
    ]
    workflow_states = [
        serialize_workflow_state(item) for item in bundle.get("workflow_states", [])
    ]
    latest_inv_status = investigations[0].status if investigations else "not_started"
    latest_wf_status = workflow_states[0].status if workflow_states else None

    ticket_summary = serialize_ticket_summary(
        bundle["ticket"],
        ai_investigation_status=latest_inv_status,
        latest_workflow_status=latest_wf_status,
    )
    latest_classification = (
        serialize_classification(bundle["classification"])
        if bundle.get("classification") is not None
        else (classifications[0] if classifications else None)
    )

    return TicketDetailResponse(
        ticket=ticket_summary,
        classification=latest_classification,
        classifications=classifications,
        investigations=investigations,
        diagnostics=[
            serialize_diagnostic(item) for item in bundle.get("diagnostics", [])
        ],
        remediation_proposals=[
            serialize_proposal(item)
            for item in bundle.get("remediation_proposals", [])
        ],
        approval_requests=[
            serialize_approval(item) for item in bundle.get("approval_requests", [])
        ],
        tool_executions=[
            serialize_tool_execution(item)
            for item in bundle.get("tool_executions", [])
        ],
        messages=[
            serialize_ticket_message(item) for item in bundle.get("messages", [])
        ],
        workflow_states=workflow_states,
        audit_logs=[
            serialize_audit_log(item) for item in bundle.get("audit_logs", [])
        ],
    )


def _fetch_ticket_detail_or_raise(
    db: Session, ticket_id: str, user: CurrentUser
) -> TicketDetailResponse:
    try:
        bundle = TicketService.get_ticket_detail(db, ticket_id=ticket_id, user=user)
    except TicketNotFoundError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except TicketAccessDeniedError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    return _serialize_ticket_detail_bundle(bundle)


@router.get("", response_model=TicketListResponse)
def list_tickets(
    current_user: CurrentUser,
    db: Session = Depends(get_db),
    search: str | None = Query(default=None),
    category: str | None = Query(default=None),
    priority: str | None = Query(default=None),
    status: str | None = Query(default=None),
    sort_by: str = Query(default="created_at"),
    sort_dir: str = Query(default="desc"),
) -> TicketListResponse:
    """List support tickets filtered by query parameters and RBAC visibility."""
    items = TicketService.list_tickets(
        db,
        user=current_user,
        search=search,
        category=category,
        priority=priority,
        status=status,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    validated = [TicketSummaryOut.model_validate(item) for item in items]
    return TicketListResponse(items=validated, total=len(validated))


@router.post(
    "",
    response_model=TicketDetailResponse,
    status_code=http_status.HTTP_201_CREATED,
)
def create_ticket(
    payload: TicketCreate,
    current_user: CurrentUser,
    db: Session = Depends(get_db),
) -> TicketDetailResponse:
    """Create a support ticket and optionally launch the 15-node AI workflow."""
    ticket = TicketService.create_ticket(
        db,
        user=current_user,
        subject=payload.subject,
        description=payload.description,
        category=payload.category,
        affected_system=payload.affected_system,
        urgency=payload.urgency,
        auto_investigate=payload.auto_investigate,
    )
    return _fetch_ticket_detail_or_raise(db, ticket.id, current_user)


@router.get("/{ticket_id}", response_model=TicketDetailResponse)
def get_ticket_detail(
    ticket_id: str,
    current_user: CurrentUser,
    db: Session = Depends(get_db),
) -> TicketDetailResponse:
    """Retrieve a ticket's full investigation, diagnostic, approval, and workflow bundle."""
    return _fetch_ticket_detail_or_raise(db, ticket_id, current_user)


@router.post("/{ticket_id}/investigate", response_model=TicketDetailResponse)
def investigate_ticket(
    ticket_id: str,
    current_user: CurrentUser,
    db: Session = Depends(get_db),
) -> TicketDetailResponse:
    """Trigger or re-run the 15-node LangGraph AI investigation workflow on a ticket."""
    try:
        TicketService.run_investigation(db, ticket_id=ticket_id, user=current_user)
    except TicketNotFoundError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except TicketAccessDeniedError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    return _fetch_ticket_detail_or_raise(db, ticket_id, current_user)


@router.post(
    "/{ticket_id}/messages",
    response_model=TicketMessageOut,
    status_code=http_status.HTTP_201_CREATED,
)
def add_ticket_message(
    ticket_id: str,
    payload: TicketMessageCreate,
    current_user: CurrentUser,
    db: Session = Depends(get_db),
) -> TicketMessageOut:
    """Append a user comment or internal engineering note (Engineers/Admins only)."""
    try:
        msg = TicketService.add_message(
            db,
            ticket_id=ticket_id,
            user=current_user,
            body=payload.body,
            is_internal=payload.is_internal,
        )
    except TicketNotFoundError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except TicketAccessDeniedError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    loaded = db.scalar(
        select(TicketMessage)
        .options(joinedload(TicketMessage.sender))
        .where(TicketMessage.id == msg.id)
    )
    return serialize_ticket_message(loaded or msg)


@router.post("/{ticket_id}/reopen", response_model=TicketDetailResponse)
def reopen_ticket(
    ticket_id: str,
    payload: TicketReopenRequest,
    current_user: CurrentUser,
    db: Session = Depends(get_db),
) -> TicketDetailResponse:
    """Reopen a resolved or closed ticket if the issue persists or recurred."""
    try:
        TicketService.reopen_ticket(
            db,
            ticket_id=ticket_id,
            user=current_user,
            reason=payload.reason,
        )
    except TicketNotFoundError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except TicketAccessDeniedError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    return _fetch_ticket_detail_or_raise(db, ticket_id, current_user)


@router.post("/{ticket_id}/confirm-resolution", response_model=TicketDetailResponse)
def confirm_ticket_resolution(
    ticket_id: str,
    payload: TicketConfirmRequest,
    current_user: CurrentUser,
    db: Session = Depends(get_db),
) -> TicketDetailResponse:
    """Confirm or reject ticket resolution after remediation."""
    try:
        TicketService.confirm_ticket_resolution(
            db,
            ticket_id=ticket_id,
            user=current_user,
            resolved=payload.resolved,
            comment=payload.comment,
        )
    except TicketNotFoundError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except TicketAccessDeniedError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    return _fetch_ticket_detail_or_raise(db, ticket_id, current_user)


@router.post("/{ticket_id}/attachments", response_model=AttachmentUploadResponse)
async def upload_ticket_attachment(
    ticket_id: str,
    request: Request,
    current_user: CurrentUser,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> AttachmentUploadResponse:
    """
    Validate file extension & byte limit, sanitize filename against path
    traversal, store locally in ``UPLOAD_DIR``, and attach metadata to the ticket.
    """
    # Enforce ticket existence + RBAC access consistently via TicketService
    _fetch_ticket_detail_or_raise(db, ticket_id, current_user)

    ticket = db.scalar(
        select(Ticket).where(
            or_(Ticket.id == ticket_id, Ticket.ticket_number == ticket_id)
        )
    )
    if ticket is None:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="Ticket not found.",
        )

    settings = get_settings()
    raw_name = (file.filename or "").replace("\x00", "").strip()
    if not raw_name:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file must have a valid filename.",
        )

    # Extract basename across Unix/Windows separators and sanitize stem
    basename = Path(raw_name.replace("\\", "/")).name
    if not basename or ".." in basename:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail="Invalid filename.",
        )

    ext = Path(basename).suffix.lower()
    if not ext or ext not in settings.ALLOWED_UPLOAD_EXTENSIONS:
        allowed = ", ".join(settings.ALLOWED_UPLOAD_EXTENSIONS)
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail=f"File extension '{ext or 'none'}' is not permitted. Allowed: {allowed}.",
        )

    raw_stem = Path(basename).stem
    safe_stem = _SAFE_FILENAME_CHARS_RE.sub("_", raw_stem).strip("._-") or "attachment"
    safe_display_name = f"{safe_stem[:80]}{ext}"
    stored_filename = f"{uuid.uuid4().hex[:12]}_{safe_display_name}"

    chunks: list[bytes] = []
    total_bytes = 0
    chunk_size = 64 * 1024
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > settings.MAX_UPLOAD_BYTES:
            await file.close()
            raise HTTPException(
                status_code=413,
                detail=f"Uploaded file exceeds maximum allowed size of {settings.MAX_UPLOAD_BYTES} bytes.",
            )
        chunks.append(chunk)
    await file.close()

    base_upload_dir = Path(settings.UPLOAD_DIR).resolve()
    ticket_upload_dir = (base_upload_dir / ticket.id).resolve()
    if not ticket_upload_dir.is_relative_to(base_upload_dir):
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail="Invalid upload path.",
        )
    ticket_upload_dir.mkdir(parents=True, exist_ok=True)

    target_path = (ticket_upload_dir / stored_filename).resolve()
    if not target_path.is_relative_to(ticket_upload_dir):
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail="Invalid attachment destination path.",
        )

    target_path.write_bytes(b"".join(chunks))

    attachment_meta: dict[str, Any] = {
        "filename": safe_display_name,
        "stored_filename": stored_filename,
        "content_type": file.content_type or "application/octet-stream",
        "size_bytes": total_bytes,
        "uploaded_by": current_user.email,
        "uploaded_at": utc_now().isoformat(),
    }

    existing_attachments = list(ticket.attachments_json or [])
    existing_attachments.append(attachment_meta)
    ticket.attachments_json = existing_attachments
    flag_modified(ticket, "attachments_json")

    record_audit_event(
        db,
        event_type="ticket.attachment_uploaded",
        resource_type="ticket",
        resource_id=ticket.id,
        ticket_id=ticket.id,
        action="upload_attachment",
        outcome="success",
        actor=current_user,
        ip_address=get_client_ip(request),
        details={
            "filename": safe_display_name,
            "stored_filename": stored_filename,
            "size_bytes": total_bytes,
            "content_type": attachment_meta["content_type"],
        },
    )
    db.commit()

    return AttachmentUploadResponse(
        filename=safe_display_name,
        stored_filename=stored_filename,
        content_type=attachment_meta["content_type"],
        size_bytes=total_bytes,
        attachments=serialize_attachments(ticket.attachments_json),
    )
