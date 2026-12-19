import uuid
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Query, Response, status
from fastapi.responses import JSONResponse, StreamingResponse

from app.api.deps import DB, CurrentPrincipal
from app.db.session import tenant_session
from app.modules.studio import service
from app.modules.studio.schemas import (
    DocumentDetail,
    DocumentOut,
    DocumentUpdate,
    GenerateRequest,
    RestoreRequest,
    ReviseRequest,
    SaveDetail,
    SaveOut,
    ShareIn,
    ShareOut,
    TemplateOut,
)

router = APIRouter(prefix="/v1/studio", tags=["drafting studio"])

_STREAM: dict[int | str, dict[str, Any]] = {
    200: {
        "content": {"text/event-stream": {}},
        "description": "meta, notice*, delta*, then done (the stored document) or error",
    }
}
_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


@router.get("/templates", response_model=list[TemplateOut])
async def list_templates(p: CurrentPrincipal) -> list[dict[str, Any]]:
    """Document types the studio can draft, grouped by category, with the facts each asks for."""
    service._staff(p)
    return service.templates()


@router.post("/documents", response_class=StreamingResponse, responses=_STREAM)
async def generate(body: GenerateRequest, p: CurrentPrincipal) -> StreamingResponse:
    """Draft a new document from a template, the lawyer's facts and instructions. No matter or source
    documents are used. Streams Server-Sent Events; validation errors come back as problem+json first."""
    async with tenant_session(p.firm_id) as db:  # committed before the stream starts
        prep = await service.prepare_generate(db, p, body)
    return StreamingResponse(service.run(prep), media_type="text/event-stream", headers=_HEADERS)


@router.post("/documents/{document_id}/revise", response_class=StreamingResponse, responses=_STREAM)
async def revise(document_id: uuid.UUID, body: ReviseRequest, p: CurrentPrincipal) -> StreamingResponse:
    """Write a new version of a finished document with the requested changes. The earlier version is kept."""
    async with tenant_session(p.firm_id) as db:
        prep = await service.prepare_revise(db, p, document_id, body)
    return StreamingResponse(service.run(prep), media_type="text/event-stream", headers=_HEADERS)


@router.get("/documents", response_model=list[DocumentOut])
async def list_documents(
    p: CurrentPrincipal,
    db: DB,
    q: Annotated[str | None, Query(max_length=200, description="Search titles and text")] = None,
    template: Annotated[str | None, Query(max_length=40)] = None,
    mine: bool = False,
    matter_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[DocumentOut]:
    """Studio documents you may see, newest first; one row per document showing its latest version. That is
    your own, those shared with you, and those in matters you are a member of (walls apply)."""
    return await service.list_documents(db, p, q, template, mine, limit, matter_id)


@router.get("/documents/{document_id}", response_model=DocumentDetail)
async def get_document(document_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> DocumentDetail:
    return await service.detail(db, p, document_id)


_CONFLICT: dict[int | str, dict[str, Any]] = {
    409: {"description": "Someone saved the text after `base_version`: `current` says who and when"}
}


def _conflict(e: service.EditConflict) -> JSONResponse:
    return JSONResponse(
        status_code=e.status,
        media_type="application/problem+json",
        content={
            "type": "about:blank",
            "title": e.title,
            "status": e.status,
            "detail": e.detail,
            "current": e.current,
        },
    )


@router.patch("/documents/{document_id}", response_model=DocumentDetail, responses=_CONFLICT)
async def update_document(
    document_id: uuid.UUID, body: DocumentUpdate, p: CurrentPrincipal, db: DB
) -> DocumentDetail | JSONResponse:
    """Rename, save hand edits to the text (each save is kept as a version), or move the document into or out of
    a matter. Send `base_version` with edited text: if someone saved since, the answer is 409 and nothing is
    saved; send `force` to save on top."""
    try:
        return await service.update_document(db, p, document_id, body)
    except service.EditConflict as e:
        return _conflict(e)


@router.get("/documents/{document_id}/saves", response_model=list[SaveOut])
async def list_saves(document_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> list[SaveOut]:
    """Every saved state of this version's text, newest first: as written, each hand edit, each restore."""
    return await service.list_saves(db, p, document_id)


@router.get("/documents/{document_id}/saves/{version_no}", response_model=SaveDetail)
async def get_save(document_id: uuid.UUID, version_no: int, p: CurrentPrincipal, db: DB) -> SaveDetail:
    return await service.get_save(db, p, document_id, version_no)


@router.post(
    "/documents/{document_id}/saves/{version_no}/restore", response_model=DocumentDetail, responses=_CONFLICT
)
async def restore_save(
    document_id: uuid.UUID, version_no: int, body: RestoreRequest, p: CurrentPrincipal, db: DB
) -> DocumentDetail | JSONResponse:
    """Make a saved version the current text again. It is saved as a new version; nothing is lost."""
    try:
        return await service.restore_save(db, p, document_id, version_no, body)
    except service.EditConflict as e:
        return _conflict(e)


@router.get("/documents/{document_id}/shares", response_model=list[ShareOut])
async def list_shares(document_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> list[ShareOut]:
    """Who else sees a document without a matter (its owner always does)."""
    return await service.list_shares(db, p, document_id)


@router.put("/documents/{document_id}/shares/{user_id}", response_model=list[ShareOut])
async def share(
    document_id: uuid.UUID, user_id: uuid.UUID, body: ShareIn, p: CurrentPrincipal, db: DB
) -> list[ShareOut]:
    """The owner shares the document (every version) with a colleague, to view or to edit."""
    return await service.share(db, p, document_id, user_id, body)


@router.delete("/documents/{document_id}/shares/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def unshare(document_id: uuid.UUID, user_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> Response:
    await service.unshare(db, p, document_id, user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(document_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> Response:
    """Remove the document and all its versions from the history (kept in the audit trail)."""
    await service.delete_document(db, p, document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/documents/{document_id}/export")
async def export(document_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> Response:
    """The document as Word (.docx): placeholders highlighted, drafting notes at the end."""
    data, filename = await service.export_docx(db, p, document_id)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )
