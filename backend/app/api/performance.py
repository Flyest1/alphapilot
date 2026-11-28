from typing import Any

from fastapi import APIRouter, Depends

from app.api.dependencies import get_repository
from app.db.supabase_client import Repository

router = APIRouter(prefix="/api/performance-logs", tags=["performance"])


@router.get("")
def list_performance_logs(repository: Repository = Depends(get_repository)) -> list[dict[str, Any]]:
    return repository.performance_log_history(limit=500)
