import uuid
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Query, Response, status

from app.api.deps import DB, CurrentPrincipal
from app.modules.contracts import ask as asking
from app.modules.contracts import service, views
from app.modules.contracts.dates import State
from app.modules.contracts.schemas import (
    AskIn,
    AskOut,
    ContractCreate,
    ContractDetail,
    ContractOut,
    ContractPatch,
    DeadlineCreate,
    DeadlineOut,
    DeadlinePatch,
    ScanIn,
    ScanStatus,
    ShareIn,
    Status,
    Summary,
)

router = APIRouter(tags=["contracts and deadlines"])

MatterFilter = Annotated[
    uuid.UUID | None, Query(description="One matter. Default: every matter you can open")
]


def _file(data: bytes, filename: str, mime: str) -> Response:
    return Response(
        content=data,
        media_type=mime,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


# --------------------------------------------------------------------------- contracts


@router.get("/v1/contracts", response_model=list[ContractOut])
async def list_contracts(
    p: CurrentPrincipal,
    db: DB,
    matter_id: MatterFilter = None,
    state: State | None = None,
    q: Annotated[str | None, Query(max_length=200, description="In title, parties, notes or matter")] = None,
) -> list[ContractOut]:
    """The contract register, soonest end date first."""
    return await service.list_contracts(db, p, matter_id, state, q)


@router.get("/v1/contracts/export")
async def export_register(p: CurrentPrincipal, db: DB, matter_id: MatterFilter = None) -> Response:
    """Excel: the register, and every deadline with its source."""
    data = await service.export_register(db, p, matter_id)
    return _file(data, "contracts.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@router.post("/v1/contracts/ask", response_model=AskOut)
async def ask_contracts(body: AskIn, p: CurrentPrincipal, db: DB) -> AskOut:
    """Ask a question of the contract register, across every matter you can open or one of them."""
    return await asking.ask(db, p, body)


@router.post(
    "/v1/matters/{matter_id}/contracts", response_model=ContractDetail, status_code=status.HTTP_201_CREATED
)
async def create_contract(
    matter_id: uuid.UUID, body: ContractCreate, p: CurrentPrincipal, db: DB
) -> ContractDetail:
    """Add a contract by hand. To have one read from its document, use the matter's deadline scan."""
    return await service.create_contract(db, p, matter_id, body)


@router.get("/v1/contracts/{contract_id}", response_model=ContractDetail)
async def get_contract(contract_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> ContractDetail:
    """Its terms, the quote behind each one, and its deadlines."""
    return await service.contract_detail(db, p, contract_id)


@router.patch("/v1/contracts/{contract_id}", response_model=ContractDetail)
async def patch_contract(
    contract_id: uuid.UUID, body: ContractPatch, p: CurrentPrincipal, db: DB
) -> ContractDetail:
    """Correct the terms, renew (new `expiry_date`) or terminate (`terminated_on`). Its deadlines follow."""
    return await service.patch_contract(db, p, contract_id, body)


@router.post("/v1/contracts/{contract_id}/confirm", response_model=ContractDetail)
async def confirm_contract(contract_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> ContractDetail:
    """Record that you have checked the terms against the document."""
    return await service.confirm_contract(db, p, contract_id)


@router.post(
    "/v1/contracts/{contract_id}/shares", response_model=ContractDetail, status_code=status.HTTP_201_CREATED
)
async def share_contract(
    contract_id: uuid.UUID, body: ShareIn, p: CurrentPrincipal, db: DB
) -> ContractDetail:
    """Matter lead or partner: let a colleague off the matter read this contract and its deadlines, not its documents."""
    return await service.share_contract(db, p, contract_id, body)


@router.delete("/v1/contracts/{contract_id}/shares/{user_id}", response_model=ContractDetail)
async def unshare_contract(
    contract_id: uuid.UUID, user_id: uuid.UUID, p: CurrentPrincipal, db: DB
) -> ContractDetail:
    return await service.unshare_contract(db, p, contract_id, user_id)


@router.get("/v1/contracts/{contract_id}/summary.docx")
async def contract_summary(contract_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> Response:
    """One page in Word: the terms with the words each was read from, the open dates, and whether it was checked."""
    data, filename = await service.summary_docx(db, p, contract_id)
    return _file(
        data, quote(filename), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )


@router.delete("/v1/contracts/{contract_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_contract(contract_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> Response:
    """Take it off the register. The document stays in the Vault."""
    await service.delete_contract(db, p, contract_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------- deadlines


@router.get("/v1/deadlines", response_model=list[DeadlineOut])
async def list_deadlines(
    p: CurrentPrincipal,
    db: DB,
    matter_id: MatterFilter = None,
    status: Status | Literal["all"] = "open",
    within_days: Annotated[int | None, Query(ge=0, le=3650, description="Overdue ones are included")] = None,
    overdue: bool = False,
    to_check: Annotated[bool, Query(description="Found by the model and not confirmed yet")] = False,
    mine: Annotated[bool, Query(description="Assigned to you")] = False,
) -> list[DeadlineOut]:
    """Deadlines across your matters, earliest first."""
    return await service.list_deadlines(
        db,
        p,
        matter_id=matter_id,
        status=status,
        within_days=within_days,
        overdue=overdue,
        to_check=to_check,
        mine=mine,
    )


@router.get("/v1/deadlines/summary", response_model=Summary)
async def deadline_summary(p: CurrentPrincipal, db: DB, matter_id: MatterFilter = None) -> Summary:
    return await service.summary(db, p, matter_id)


@router.get("/v1/deadlines/calendar.ics")
async def export_calendar(
    p: CurrentPrincipal, db: DB, matter_id: MatterFilter = None, mine: bool = False
) -> Response:
    """Open deadlines as a calendar file with reminders, for Outlook, Google Calendar or a phone."""
    data = await service.export_calendar(db, p, matter_id, mine)
    return _file(data, "deadlines.ics", "text/calendar; charset=utf-8")


@router.post(
    "/v1/matters/{matter_id}/deadlines", response_model=DeadlineOut, status_code=status.HTTP_201_CREATED
)
async def create_deadline(
    matter_id: uuid.UUID, body: DeadlineCreate, p: CurrentPrincipal, db: DB
) -> DeadlineOut:
    return await service.create_deadline(db, p, matter_id, body)


@router.patch("/v1/deadlines/{deadline_id}", response_model=DeadlineOut)
async def patch_deadline(
    deadline_id: uuid.UUID, body: DeadlinePatch, p: CurrentPrincipal, db: DB
) -> DeadlineOut:
    """Confirm, correct, assign, mark done or dismiss."""
    return await service.patch_deadline(db, p, deadline_id, body)


@router.get("/v1/matters/{matter_id}/deadline-scan", response_model=ScanStatus)
async def scan_status(matter_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> ScanStatus:
    """How many documents have been read for dates, the running job, and anything that needs a look."""
    return await service.scan_status(db, p, matter_id)


@router.post(
    "/v1/matters/{matter_id}/deadline-scan", response_model=ScanStatus, status_code=status.HTTP_202_ACCEPTED
)
async def start_scan(matter_id: uuid.UUID, body: ScanIn, p: CurrentPrincipal, db: DB) -> ScanStatus:
    """Read documents in the background: agreements join the register, and dates ahead become deadlines."""
    return await service.start_scan(db, p, matter_id, body)


# --------------------------------------------------------------------------- saved views


@router.get("/v1/views", response_model=list[views.ViewOut])
async def list_views(p: CurrentPrincipal, db: DB, page: views.Page | None = None) -> list[views.ViewOut]:
    """Your saved views of the Deadlines and Contracts lists, then those colleagues shared."""
    return await views.list_views(db, p, page)


@router.post("/v1/views", response_model=views.ViewOut, status_code=status.HTTP_201_CREATED)
async def create_view(body: views.ViewIn, p: CurrentPrincipal, db: DB) -> views.ViewOut:
    return await views.create_view(db, p, body)


@router.patch("/v1/views/{view_id}", response_model=views.ViewOut)
async def patch_view(view_id: uuid.UUID, body: views.ViewPatch, p: CurrentPrincipal, db: DB) -> views.ViewOut:
    return await views.patch_view(db, p, view_id, body)


@router.delete("/v1/views/{view_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_view(view_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> Response:
    await views.delete_view(db, p, view_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
