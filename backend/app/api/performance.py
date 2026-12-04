from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends

from app.api.dependencies import get_repository
from app.db.supabase_client import Repository

router = APIRouter(prefix="/api/performance-logs", tags=["performance"])


@router.get("")
def list_performance_logs(
    repository: Repository = Depends(get_repository), report_id: UUID | None = None
) -> list[dict[str, Any]]:
    if report_id is not None:
        return repository.dashboard_report_returns(str(report_id))
    return repository.performance_log_history(limit=500)
