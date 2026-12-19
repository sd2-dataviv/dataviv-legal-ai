import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.api.deps import DB, CurrentPrincipal
from app.modules.clauses import check, service
from app.modules.clauses.schemas import (
    CheckIn,
    CheckOut,
    ClauseIn,
    ClauseOut,
    ClausePatch,
    PlaybookBrief,
    TextCheckIn,
)

router = APIRouter(tags=["clause library"])


@router.get("/v1/clauses", response_model=list[ClauseOut])
async def list_clauses(
    p: CurrentPrincipal,
    db: DB,
    q: Annotated[str | None, Query(max_length=200, description="In title, text or guidance")] = None,
    category: Annotated[str | None, Query(max_length=60)] = None,
) -> list[ClauseOut]:
    """The firm's standard clauses, by category."""
    return await service.list_clauses(db, p, q, category)


@router.post("/v1/clauses", response_model=ClauseOut, status_code=status.HTTP_201_CREATED)
async def create_clause(body: ClauseIn, p: CurrentPrincipal, db: DB) -> ClauseOut:
    """Partners and admins."""
    return await service.create_clause(db, p, body)


@router.post("/v1/clauses/starter", response_model=list[ClauseOut], status_code=status.HTTP_201_CREATED)
async def add_starter(p: CurrentPrincipal, db: DB) -> list[ClauseOut]:
    """Partners and admins: fill an empty library with starter clauses for an Indian practice, to adapt."""
    return await service.add_starter(db, p)


@router.get("/v1/clauses/playbooks", response_model=list[PlaybookBrief])
async def list_playbooks(p: CurrentPrincipal, db: DB) -> list[PlaybookBrief]:
    """Playbooks to check text against. A firm with none gets the starter set (NDA, services, employment,
    supply, software licence, lease, share purchase) the first time anyone asks."""
    return await service.list_playbooks(db, p)


@router.post(
    "/v1/clauses/starter-playbooks", response_model=list[PlaybookBrief], status_code=status.HTTP_201_CREATED
)
async def add_starter_playbooks(p: CurrentPrincipal, db: DB) -> list[PlaybookBrief]:
    """Partners and admins: add any starter playbook the firm does not have yet, to review and adapt."""
    return await service.add_starter_playbooks(db, p)


@router.post("/v1/clauses/check", response_model=CheckOut)
async def check_text(body: TextCheckIn, p: CurrentPrincipal) -> CheckOut:
    """Check any text against a playbook: a studio document's editor, a contract, pasted wording. Same answer as
    the draft check. No database connection is held while the model reads."""
    return await check.check_text(p, body)


@router.patch("/v1/clauses/{clause_id}", response_model=ClauseOut)
async def patch_clause(clause_id: uuid.UUID, body: ClausePatch, p: CurrentPrincipal, db: DB) -> ClauseOut:
    return await service.patch_clause(db, p, clause_id, body)


@router.delete("/v1/clauses/{clause_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_clause(clause_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> Response:
    await service.delete_clause(db, p, clause_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/v1/drafts/{draft_id}/clause-check", response_model=CheckOut)
async def check_draft(draft_id: uuid.UUID, body: CheckIn, p: CurrentPrincipal) -> CheckOut:
    """Judge the draft's working copy against a playbook: position, the draft's words, a reason, suggested wording.
    No database connection is held while the model reads (it opens its own short transactions)."""
    return await check.check_draft(p, draft_id, body)
