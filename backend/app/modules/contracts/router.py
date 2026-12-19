import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, File, Query, Response, UploadFile, status

from app.api.deps import DB, CurrentPrincipal
from app.modules.contracts import ask as asking
from app.modules.contracts import importer, service, views
from app.modules.contracts.dates import State
from app.modules.contracts.schemas import (
    AskIn,
    AskOut,
    AskThread,
    AskTurn,
    BulkScanOut,
    ClauseItem,
    ContractCreate,
    ContractDetail,
    ContractOut,
    ContractPatch,
    ContractText,
    ContractType,
    DeadlineCreate,
    DeadlineOut,
    DeadlinePatch,
    EndIn,
    ImportOut,
    Kind,
    RenewIn,
    ScanIn,
    ScanStatus,
    ShareIn,
    Stage,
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
    q: Annotated[
        str | None,
        Query(max_length=200, description="In title, parties, counterparty, notes, matter or client"),
    ] = None,
    stage: Stage | None = None,
    contract_type: ContractType | None = None,
    owner_id: uuid.UUID | None = None,
    mine: Annotated[bool, Query(description="Contracts you look after")] = False,
    client: Annotated[str | None, Query(max_length=200)] = None,
    department: Annotated[str | None, Query(max_length=100)] = None,
    ends_from: date | None = None,
    ends_to: date | None = None,
    shared: Annotated[bool, Query(description="Only contracts shared with you")] = False,
    min_amount: Decimal | None = None,
    max_amount: Decimal | None = None,
    unchecked: Annotated[bool, Query(description="Terms not checked by a person yet")] = False,
    ending: Annotated[bool, Query(description="Ending soon, or past an automatic renewal to check")] = False,
) -> list[ContractOut]:
    """The contract register, soonest end date first."""
    f = service.ContractFilter(
        state=state,
        q=q,
        stage=stage,
        contract_type=contract_type,
        owner_id=owner_id,
        mine=mine,
        client=client,
        department=department,
        ends_from=ends_from,
        ends_to=ends_to,
        shared=shared,
        min_amount=min_amount,
        max_amount=max_amount,
        unchecked=unchecked,
        ending=ending,
    )
    return await service.list_contracts(db, p, matter_id, f=f)


@router.get("/v1/contracts/export")
async def export_register(p: CurrentPrincipal, db: DB, matter_id: MatterFilter = None) -> Response:
    """Excel: the register, and every deadline with its source."""
    data = await service.export_register(db, p, matter_id)
    return _file(data, "contracts.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@router.post("/v1/contracts/ask", response_model=AskOut)
async def ask_contracts(body: AskIn, p: CurrentPrincipal) -> AskOut:
    """Ask a question of your contracts: the register's terms and their documents, across every matter you can
    open, one matter or one contract. Pass `thread_id` to carry on a conversation."""
    return await asking.ask(p, body)


@router.get("/v1/contracts/ask/threads", response_model=list[AskThread])
async def ask_threads(p: CurrentPrincipal, db: DB, contract_id: uuid.UUID | None = None) -> list[AskThread]:
    """Your conversations with the contracts, newest first."""
    return await asking.threads(db, p, contract_id)


@router.get("/v1/contracts/ask/threads/{thread_id}", response_model=list[AskTurn])
async def ask_thread(thread_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> list[AskTurn]:
    return await asking.thread(db, p, thread_id)


@router.delete("/v1/contracts/ask/threads/{thread_id}", status_code=status.HTTP_204_NO_CONTENT)
async def forget_thread(thread_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> Response:
    await asking.forget(db, p, thread_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/v1/deadline-scan", response_model=BulkScanOut, status_code=status.HTTP_202_ACCEPTED)
async def scan_everything(p: CurrentPrincipal, db: DB) -> BulkScanOut:
    """Read every unread document in every matter you can change, for contracts and dates."""
    return await service.bulk_scan(db, p)


@router.post("/v1/matters/{matter_id}/contracts/import", response_model=ImportOut)
async def import_register(
    matter_id: uuid.UUID,
    p: CurrentPrincipal,
    db: DB,
    file: Annotated[
        UploadFile, File(description="An Excel workbook (.xlsx) or a CSV file; first row = column names")
    ],
) -> ImportOut:
    """Bring an existing contract register into this matter. Rows already on the register are skipped."""
    data = await file.read(importer.MAX_BYTES + 1)
    return await importer.import_register(db, p, matter_id, file.filename or "register.xlsx", data)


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


@router.post("/v1/contracts/{contract_id}/renew", response_model=ContractDetail)
async def renew_contract(
    contract_id: uuid.UUID, body: RenewIn, p: CurrentPrincipal, db: DB
) -> ContractDetail:
    """Record a renewal. The old term's dates are closed and kept; the new term's dates become deadlines."""
    return await service.renew_contract(db, p, contract_id, body)


@router.post("/v1/contracts/{contract_id}/end", response_model=ContractDetail)
async def end_contract(contract_id: uuid.UUID, body: EndIn, p: CurrentPrincipal, db: DB) -> ContractDetail:
    """Terminate it, today or from a later day."""
    return await service.end_contract(db, p, contract_id, body)


@router.get("/v1/contracts/{contract_id}/clauses", response_model=list[ClauseItem])
async def contract_clauses(contract_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> list[ClauseItem]:
    """The clauses of its document, by heading, in order."""
    return await asking.clauses(db, p, contract_id)


@router.get("/v1/contracts/{contract_id}/text", response_model=ContractText)
async def contract_text(contract_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> ContractText:
    """Its document's text, e.g. to check it against a playbook."""
    return await asking.contract_text(db, p, contract_id)


@router.get("/v1/contracts/{contract_id}/document")
async def contract_document(contract_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> Response:
    """The contract's document, for the matter team and for those it was shared with, document included."""
    data, mime, filename = await service.contract_document(db, p, contract_id)
    return Response(
        content=data,
        media_type=mime,
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(filename)}"},
    )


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
    kind: Kind | None = None,
    assigned_to: uuid.UUID | None = None,
    due_from: date | None = None,
    due_to: date | None = None,
    contracts_only: Annotated[bool, Query(description="Only deadlines of contracts")] = False,
    shared: Annotated[bool, Query(description="Only deadlines of contracts shared with you")] = False,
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
        kind=kind,
        assigned_to=assigned_to,
        due_from=due_from,
        due_to=due_to,
        contracts_only=contracts_only,
        shared_only=shared,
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
