from typing import Any

from fastapi import APIRouter, Depends

from app.api.dependencies import get_repository
from app.config import get_env_application_defaults, resolve_application_settings
from app.services.buy_scorecard import buy_scorecard
from app.db.supabase_client import Repository
from app.services.recommendation_stats_service import RecommendationStatsService

router = APIRouter(prefix="/api/recommendation-stats", tags=["recommendations"])


@router.get("")
def get_recommendation_stats(
    repository: Repository = Depends(get_repository),
) -> dict[str, Any]:
    return RecommendationStatsService(repository).compute_stats()


@router.get("/buy-scorecard")
def get_buy_scorecard(repository: Repository = Depends(get_repository)) -> dict[str, Any]:
    settings = resolve_application_settings(
        repository.get_settings(), get_env_application_defaults()
    )
    return buy_scorecard(repository.buy_scorecard_evidence(), settings)
