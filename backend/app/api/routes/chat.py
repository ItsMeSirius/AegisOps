"""RBAC-scoped Enterprise AI Support Chat endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.agent.chat_agent import SupportChatAgent
from app.api.deps import CurrentUser, rate_limit_dependency
from app.db.session import get_db
from app.schemas.api import ChatRequest, ChatResponse

router = APIRouter(
    prefix="/api/v1/chat",
    tags=["chat"],
    dependencies=[Depends(rate_limit_dependency)],
)


@router.post("", response_model=ChatResponse)
def chat_with_support_agent(
    payload: ChatRequest,
    current_user: CurrentUser,
    db: Session = Depends(get_db),
) -> ChatResponse:
    """
    Answer user support queries strictly scoped to tickets the caller is
    authorized to access under RBAC.
    """
    try:
        result = SupportChatAgent.answer(
            db,
            current_user,
            payload.message,
            ticket_id=payload.ticket_id,
        )
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return ChatResponse(
        reply=str(result.get("reply", "")),
        referenced_ticket_numbers=list(result.get("referenced_ticket_numbers", [])),
        suggested_followups=list(result.get("suggested_followups", [])),
        is_fallback=bool(result.get("is_fallback", False)),
        provider=str(result.get("provider", "")),
        model=str(result.get("model", "")),
    )
