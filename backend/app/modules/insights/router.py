import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import DB, CurrentPrincipal
from app.modules.insights import service
from app.modules.insights.schemas import Insights

router = APIRouter(tags=["insights"])

Days = Annotated[int, Query(ge=7, le=365, description="The period for closures, checks and approvals")]


@router.get("/v1/insights", response_model=Insights)
async def insights(
    p: CurrentPrincipal,
    db: DB,
    days: Days = 30,
    matter_id: Annotated[
        uuid.UUID | None, Query(description="One matter. Default: every matter you can open")
    ] = None,
) -> Insights:
    """Contract dashboard and team efficiency over your matters. Associates and below see only their own row."""
    return await service.for_matters(db, p, matter_id, days)


@router.get("/v1/admin/insights", response_model=Insights)
async def firm_insights(p: CurrentPrincipal, db: DB, days: Days = 30) -> Insights:
    """Firm admins: the same counts over every matter in the firm, with no titles. Each view is audited."""
    return await service.for_firm(db, p, days)
