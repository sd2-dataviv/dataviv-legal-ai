import uuid
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Header, Query, Request, Response, UploadFile, WebSocket, status

from app.api.deps import DB, CurrentPrincipal
from app.core.config import get_settings
from app.core.errors import Unprocessable
from app.modules.drafts import approvals, guests, live, service, suggest
from app.modules.drafts.schemas import (
    CommentCreate,
    DiffOut,
    DraftCreate,
    DraftDetail,
    DraftSummary,
    DraftUpdate,
    FromStudio,
    GuestCommentCreate,
    GuestLinkCreate,
    GuestLinkCreated,
    GuestView,
    Head,
    Kind,
    LiveSave,
    LiveText,
    PresenceIn,
    RequiredApprovers,
    ReviewDecision,
    ReviewRequest,
    RuleIn,
    RuleOut,
    SuggestionCreate,
    SuggestionOut,
    TemplateOut,
    VersionContent,
    VersionCreate,
    VersionOut,
)

router = APIRouter(tags=["drafts"])
public = APIRouter(tags=["guest access"])  # no sign-in: guest links (C4)

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


async def _read_upload(file: UploadFile | None) -> tuple[bytes | None, str | None]:
    if file is None:
        return None, None
    limit = get_settings().max_upload_mb << 20
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise Unprocessable(f"The file is larger than {get_settings().max_upload_mb} MB")
    return data, file.filename


# --------------------------------------------------------------------------- templates, studio, Word (A1, C2)


@router.get("/v1/drafts/templates", response_model=list[TemplateOut])
async def templates(p: CurrentPrincipal) -> list[TemplateOut]:
    """Contract templates to start a matter draft from (`POST /v1/matters/{id}/drafts` with `template`)."""
    return service.templates()


@router.post(
    "/v1/matters/{matter_id}/drafts/from-studio",
    response_model=DraftDetail,
    status_code=status.HTTP_201_CREATED,
)
async def from_studio(matter_id: uuid.UUID, body: FromStudio, p: CurrentPrincipal, db: DB) -> DraftDetail:
    """Send a drafting-studio document into this matter as a draft, for co-editing, comments and approval."""
    return await service.create_from_studio(db, p, matter_id, body)


@router.post(
    "/v1/matters/{matter_id}/drafts/import", response_model=DraftDetail, status_code=status.HTTP_201_CREATED
)
async def import_word(
    matter_id: uuid.UUID,
    p: CurrentPrincipal,
    db: DB,
    file: Annotated[UploadFile | None, File(description="A Word (.docx) file")] = None,
    document_id: Annotated[
        uuid.UUID | None, Form(description="Or: a Word file already in this matter")
    ] = None,
    title: Annotated[str | None, Form(max_length=200)] = None,
    kind: Annotated[Kind, Form()] = "contract",
) -> DraftDetail:
    """Open a Word file as a new draft. Tracked changes in it are accepted; its comments are counted, not kept."""
    data, filename = await _read_upload(file)
    return await service.import_word(
        db, p, matter_id, data=data, filename=filename, document_id=document_id, title=title, kind=kind
    )


@router.post("/v1/drafts/{draft_id}/import", response_model=VersionOut, status_code=status.HTTP_201_CREATED)
async def import_version(
    draft_id: uuid.UUID,
    p: CurrentPrincipal,
    db: DB,
    file: Annotated[UploadFile | None, File(description="A Word (.docx) file")] = None,
    document_id: Annotated[
        uuid.UUID | None, Form(description="Or: a Word file already in this matter")
    ] = None,
) -> VersionOut:
    """A Word file sent back (for example with the other side's tracked changes) becomes the next version.
    Compare it with the previous version to see what they changed."""
    data, filename = await _read_upload(file)
    return await service.import_word_version(
        db, p, draft_id, data=data, filename=filename, document_id=document_id
    )


# --------------------------------------------------------------------------- approval rules (C6)


@router.get("/v1/approval-rules", response_model=list[RuleOut])
async def list_rules(p: CurrentPrincipal, db: DB) -> list[RuleOut]:
    """The firm's approval rules for contract drafts."""
    return await approvals.list_rules(db, p)


@router.post("/v1/approval-rules", response_model=RuleOut, status_code=status.HTTP_201_CREATED)
async def create_rule(body: RuleIn, p: CurrentPrincipal, db: DB) -> RuleOut:
    """Partners and administrators: contracts of this type and/or value need these approvers."""
    return await approvals.create_rule(db, p, body)


@router.put("/v1/approval-rules/{rule_id}", response_model=RuleOut)
async def update_rule(rule_id: uuid.UUID, body: RuleIn, p: CurrentPrincipal, db: DB) -> RuleOut:
    return await approvals.update_rule(db, p, rule_id, body)


@router.delete("/v1/approval-rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rule(rule_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> Response:
    await approvals.delete_rule(db, p, rule_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------- guest links (C4)


@router.post(
    "/v1/drafts/{draft_id}/guest-links", response_model=GuestLinkCreated, status_code=status.HTTP_201_CREATED
)
async def create_guest_link(
    draft_id: uuid.UUID, body: GuestLinkCreate, p: CurrentPrincipal, db: DB
) -> GuestLinkCreated:
    """A link for someone outside the firm to read the current version and, if allowed, comment.
    The token is returned once; the guest page is `/ui/#/guest/<token>`."""
    return await guests.create_link(db, p, draft_id, body)


@router.post("/v1/drafts/{draft_id}/guest-links/{link_id}/revoke", response_model=DraftDetail)
async def revoke_guest_link(
    draft_id: uuid.UUID, link_id: uuid.UUID, p: CurrentPrincipal, db: DB
) -> DraftDetail:
    return await guests.revoke_link(db, p, draft_id, link_id)


@router.post("/v1/drafts/{draft_id}/guest-links/{link_id}/share-latest", response_model=DraftDetail)
async def share_latest(draft_id: uuid.UUID, link_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> DraftDetail:
    """Show the guest the draft's current version instead of the one shared before."""
    return await guests.share_latest(db, p, draft_id, link_id)


def _address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@public.get("/v1/guest", response_model=GuestView)
async def guest_view(
    request: Request, x_guest_token: Annotated[str, Header(description="The token from the guest link")]
) -> GuestView:
    """The shared version of a draft, read only, with the comments made through this link and the replies."""
    return await guests.guest_view(x_guest_token, _address(request))


@public.post("/v1/guest/comments", response_model=GuestView, status_code=status.HTTP_201_CREATED)
async def guest_comment(
    body: GuestCommentCreate,
    request: Request,
    x_guest_token: Annotated[str, Header(description="The token from the guest link")],
) -> GuestView:
    return await guests.guest_comment(x_guest_token, _address(request), body)


# --------------------------------------------------------------------------- live co-editing (Step 2c)


@router.websocket("/v1/drafts/{draft_id}/live")
async def live_socket(ws: WebSocket, draft_id: uuid.UUID) -> None:
    """Real-time co-editing over the y-websocket protocol. Send the token as the second sub-protocol:
    `new WebSocket(url, ["dataviv", token])`. Close codes: 4401 bad token, 4403 viewers cannot edit,
    4404 no access, 4423 locked for approval, 4503 live editing unavailable."""
    await live.serve(ws, draft_id)


@router.get("/v1/drafts/{draft_id}/live/text", response_model=LiveText)
async def live_text(draft_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> LiveText:
    """The shared working copy as it is right now, including changes not yet saved as a version."""
    return await service.live_text(db, p, draft_id)


@router.post(
    "/v1/drafts/{draft_id}/live/save", response_model=VersionOut, status_code=status.HTTP_201_CREATED
)
async def live_save(draft_id: uuid.UUID, body: LiveSave, p: CurrentPrincipal, db: DB) -> VersionOut:
    """Save the shared working copy as the next version, credited to everyone who changed it."""
    return await service.save_live(db, p, draft_id, body)


@router.post(
    "/v1/drafts/{draft_id}/suggestions", response_model=SuggestionOut, status_code=status.HTTP_201_CREATED
)
async def create_suggestion(
    draft_id: uuid.UUID, body: SuggestionCreate, p: CurrentPrincipal, db: DB
) -> SuggestionOut:
    """Ask the AI to edit the selection (or the whole draft). Returns a suggestion everyone sees as a redline;
    nothing changes in the draft until an editor accepts it."""
    return await suggest.create(db, p, draft_id, body)


@router.post("/v1/drafts/{draft_id}/suggestions/{suggestion_id}/accept", response_model=SuggestionOut)
async def accept_suggestion(
    draft_id: uuid.UUID, suggestion_id: uuid.UUID, p: CurrentPrincipal, db: DB
) -> SuggestionOut:
    """Apply it to the shared copy. If its text was changed meanwhile, it comes back `stale` instead."""
    return await suggest.accept(db, p, draft_id, suggestion_id)


@router.post("/v1/drafts/{draft_id}/suggestions/{suggestion_id}/reject", response_model=SuggestionOut)
async def reject_suggestion(
    draft_id: uuid.UUID, suggestion_id: uuid.UUID, p: CurrentPrincipal, db: DB
) -> SuggestionOut:
    return await suggest.reject(db, p, draft_id, suggestion_id)


@router.post(
    "/v1/matters/{matter_id}/drafts", response_model=DraftDetail, status_code=status.HTTP_201_CREATED
)
async def create_draft(matter_id: uuid.UUID, body: DraftCreate, p: CurrentPrincipal, db: DB) -> DraftDetail:
    """A blank draft, or one started from an Assistant answer (`from_message_id`)."""
    return await service.create_draft(db, p, matter_id, body)


@router.get("/v1/matters/{matter_id}/drafts", response_model=list[DraftSummary])
async def list_drafts(matter_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> list[DraftSummary]:
    return await service.list_drafts(db, p, matter_id)


@router.get("/v1/drafts/awaiting-me", response_model=list[DraftSummary])
async def awaiting_me(p: CurrentPrincipal, db: DB) -> list[DraftSummary]:
    """Drafts waiting for your approval, in every matter you can open."""
    return await service.awaiting_me(db, p)


@router.get("/v1/drafts/{draft_id}", response_model=DraftDetail)
async def get_draft(draft_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> DraftDetail:
    """Current text, every version, approval history, comments, who is here, recent activity."""
    return await service.detail(db, p, draft_id)


@router.patch("/v1/drafts/{draft_id}", response_model=DraftDetail)
async def update_draft(draft_id: uuid.UUID, body: DraftUpdate, p: CurrentPrincipal, db: DB) -> DraftDetail:
    return await service.update_meta(db, p, draft_id, body)


@router.post("/v1/drafts/{draft_id}/versions", response_model=VersionOut, status_code=status.HTTP_201_CREATED)
async def save_version(draft_id: uuid.UUID, body: VersionCreate, p: CurrentPrincipal, db: DB) -> VersionOut:
    """Save the text as a new version. 409 if someone saved after `base_version_no` (unless `force`)."""
    return await service.save_version(db, p, draft_id, body)


@router.get("/v1/drafts/{draft_id}/versions/{version_no}", response_model=VersionContent)
async def get_version(draft_id: uuid.UUID, version_no: int, p: CurrentPrincipal, db: DB) -> VersionContent:
    return await service.get_version(db, p, draft_id, version_no)


@router.post(
    "/v1/drafts/{draft_id}/versions/{version_no}/restore",
    response_model=VersionOut,
    status_code=status.HTTP_201_CREATED,
)
async def restore_version(draft_id: uuid.UUID, version_no: int, p: CurrentPrincipal, db: DB) -> VersionOut:
    """Copy an old version forward as the newest one; nothing is overwritten."""
    return await service.restore(db, p, draft_id, version_no)


@router.get("/v1/drafts/{draft_id}/diff", response_model=DiffOut)
async def diff(
    draft_id: uuid.UUID,
    p: CurrentPrincipal,
    db: DB,
    from_version: Annotated[int, Query(alias="from", ge=1)],
    to_version: Annotated[int, Query(alias="to", ge=1)],
) -> DiffOut:
    """Word-level changes between two versions."""
    return await service.diff(db, p, draft_id, from_version, to_version)


@router.get("/v1/drafts/{draft_id}/review/required", response_model=RequiredApprovers)
async def required_approvers(draft_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> RequiredApprovers:
    """Who the firm's approval rules will add if you send this draft for approval now (contracts only)."""
    return await approvals.required_approvers(db, p, draft_id)


@router.post("/v1/drafts/{draft_id}/review", response_model=DraftDetail)
async def request_review(
    draft_id: uuid.UUID, body: ReviewRequest, p: CurrentPrincipal, db: DB
) -> DraftDetail:
    """Ask one or more leads or partners on the matter to approve the current version ("any" one of them, or
    "all"). For a contract, the firm's approval rules add their approvers. Locks editing."""
    return await approvals.request_review(db, p, draft_id, body)


@router.post("/v1/drafts/{draft_id}/review/decision", response_model=DraftDetail)
async def decide(draft_id: uuid.UUID, body: ReviewDecision, p: CurrentPrincipal, db: DB) -> DraftDetail:
    """An approver approves the version, or requests changes (a note is required, and it ends the request)."""
    return await approvals.decide(db, p, draft_id, body)


@router.post("/v1/drafts/{draft_id}/review/withdraw", response_model=DraftDetail)
async def withdraw(draft_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> DraftDetail:
    return await approvals.withdraw(db, p, draft_id)


@router.post(
    "/v1/drafts/{draft_id}/comments", response_model=DraftDetail, status_code=status.HTTP_201_CREATED
)
async def add_comment(draft_id: uuid.UUID, body: CommentCreate, p: CurrentPrincipal, db: DB) -> DraftDetail:
    return await service.add_comment(db, p, draft_id, body)


@router.post("/v1/drafts/{draft_id}/comments/{comment_id}/resolve", response_model=DraftDetail)
async def resolve_comment(
    draft_id: uuid.UUID, comment_id: uuid.UUID, p: CurrentPrincipal, db: DB
) -> DraftDetail:
    return await service.resolve_comment(db, p, draft_id, comment_id)


@router.post("/v1/drafts/{draft_id}/presence", response_model=Head)
async def heartbeat(draft_id: uuid.UUID, body: PresenceIn, p: CurrentPrincipal, db: DB) -> Head:
    """Call every few seconds while the draft is open: returns the newest version and who else is here."""
    return await service.heartbeat(db, p, draft_id, body.editing)


@router.get("/v1/drafts/{draft_id}/export")
async def export(
    draft_id: uuid.UUID,
    p: CurrentPrincipal,
    db: DB,
    version: Annotated[int | None, Query(ge=1)] = None,
    changes_since: Annotated[
        int | None, Query(ge=1, description="Show the changes since this earlier version as tracked changes")
    ] = None,
) -> Response:
    """A version as Word, stamped approved or not approved, with bold, tables and clause numbering. With
    `changes_since`, the changes since that version are Word tracked changes."""
    data, filename = await service.export_docx(db, p, draft_id, version, changes_since)
    return Response(
        content=data,
        media_type=DOCX_TYPE,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )
