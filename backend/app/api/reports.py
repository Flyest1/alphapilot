from datetime import datetime
from itertools import chain
import json
import logging
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status

from fastapi.responses import StreamingResponse

from app.api.dependencies import get_repository
from app.db.supabase_client import Repository, iter_report_pages
from app.services.notification_service import NotificationService
from app.services.report_job_service import ReportGenerationLockTimeout
from app.services.report_service import ReportService
from app.services.toss_invest_service import TossInvestConfigurationError, TossInvestService
from app.utils.assets import held_assets
from app.utils.logging import log_external_failure

router = APIRouter(prefix="/api/reports", tags=["reports"])


def _run_report_job(
    app_state: Any,
    repository: Repository,
    report_type: str,
    job_id: str,
    scheduled: bool = False,
) -> None:
    try:
        with app_state.report_jobs.serialize_generation():
            job = app_state.report_jobs.get(job_id)
            if job is None or job.status not in {"queued", "running"}:
                return
            _execute_report_job(app_state, repository, report_type, job_id, scheduled)
    except ReportGenerationLockTimeout:
        job = app_state.report_jobs.get(job_id)
        if job is not None and job.status in {"queued", "running"}:
            app_state.report_jobs.mark_failed(job_id, error_category="stale_active_job")
    except Exception:
        # Background tasks have no caller to surface errors to; never leave the job active.
        logging.getLogger("alphapilot").exception(
            "report job failed before completion", extra={"job_id": job_id}
        )
        try:
            job = app_state.report_jobs.get(job_id)
            if job is not None and job.status in {"queued", "running"}:
                app_state.report_jobs.mark_failed(job_id, error_category="internal_error")
        except Exception:
            logging.getLogger("alphapilot").exception(
                "could not mark report job failed", extra={"job_id": job_id}
            )


def _execute_report_job(
    app_state: Any,
    repository: Repository,
    report_type: str,
    job_id: str,
    scheduled: bool,
) -> None:
    app_state.report_jobs.mark_running(job_id)
    toss_service = TossInvestService(repository) if scheduled else None
    toss_status = toss_service.status() if toss_service is not None else None
    toss_credentials_present = bool(
        toss_status
        and (toss_status["client_id_configured"] or toss_status["client_secret_configured"])
    )
    if toss_service is not None:
        try:
            held_toss_assets = (
                []
                if toss_credentials_present
                else [
                    asset
                    for asset in held_assets(repository.list_assets())
                    if asset.get("source") == "toss_api"
                    and asset.get("external_provider") == "toss_invest"
                ]
            )
            if toss_credentials_present or held_toss_assets:
                with app_state.report_jobs.time_step(job_id, "toss_sync"):
                    if held_toss_assets:
                        raise TossInvestConfigurationError(
                            "Toss Invest credentials are required while linked holdings remain."
                        )
                    toss_service.sync_holdings()
        except Exception as exc:
            log_external_failure(
                "toss_invest",
                exc,
                {
                    "operation": "scheduled_report_sync",
                    "report_type": report_type,
                    "job_id": job_id,
                },
            )
            app_state.report_jobs.mark_failed(job_id, error_category="toss_sync_error")
            return
    try:
        notification_service = NotificationService(repository, app_state.market_data_service)
        previous_cycle_states = notification_service.capture_cycle_states() if scheduled else {}
        report = ReportService(
            repository=repository,
            market_data_service=app_state.market_data_service,
            report_job_store=app_state.report_jobs,
            report_job_id=job_id,
        ).generate_report(
            report_type,
            generation_source="scheduled" if scheduled else "manual",
        )
        app_state.report_jobs.mark_completed(job_id, report.get("id"))
        if scheduled:
            try:
                notification_service.create_scheduled_report_notifications(
                    report,
                    previous_cycle_states,
                )
            except Exception as exc:
                log_external_failure(
                    "notifications",
                    exc,
                    {"operation": "scheduled_report_notifications", "report_type": report_type},
                )
    except Exception as exc:
        log_external_failure(
            "report_job",
            exc,
            {"operation": "generate_report", "report_type": report_type, "job_id": job_id},
        )
        app_state.report_jobs.mark_failed(job_id, error_category="internal_error")


def _start_report_job(
    report_type: str,
    endpoint_key: str,
    request: Request,
    background_tasks: BackgroundTasks,
    scheduled: bool = False,
) -> dict[str, Any]:
    if not request.app.state.rate_limiter.allow(endpoint_key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="rate limit exceeded"
        )
    generation_source = "scheduled" if scheduled else "manual"
    job, created = request.app.state.report_jobs.create_or_get_active(
        report_type,
        generation_source=generation_source,
    )
    if created:
        background_tasks.add_task(
            _run_report_job,
            request.app.state,
            request.app.state.repository,
            report_type,
            job.job_id,
            scheduled,
        )
    return job.to_dict()


@router.post("/domestic/generate", status_code=status.HTTP_202_ACCEPTED)
def generate_domestic_report(
    background_tasks: BackgroundTasks,
    request: Request,
) -> dict:
    return _start_report_job(
        "domestic",
        "/api/reports/domestic/generate",
        request,
        background_tasks,
        scheduled=True,
    )


@router.post("/global/generate", status_code=status.HTTP_202_ACCEPTED)
def generate_global_report(
    background_tasks: BackgroundTasks,
    request: Request,
) -> dict:
    return _start_report_job(
        "global",
        "/api/reports/global/generate",
        request,
        background_tasks,
        scheduled=True,
    )


@router.post("/domestic/manual-generate", status_code=status.HTTP_202_ACCEPTED)
def manually_generate_domestic_report(
    background_tasks: BackgroundTasks,
    request: Request,
) -> dict:
    return _start_report_job(
        "domestic",
        "/api/reports/domestic/manual-generate",
        request,
        background_tasks,
    )


@router.post("/global/manual-generate", status_code=status.HTTP_202_ACCEPTED)
def manually_generate_global_report(
    background_tasks: BackgroundTasks,
    request: Request,
) -> dict:
    return _start_report_job(
        "global",
        "/api/reports/global/manual-generate",
        request,
        background_tasks,
    )


@router.get("/manual-jobs/{job_id}")
def get_manual_report_job(job_id: str, request: Request) -> dict:
    job = request.app.state.report_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="job not found")
    return job.to_dict()


@router.get("/latest")
def get_latest_reports(repository: Repository = Depends(get_repository)) -> dict:
    return {
        "domestic": repository.get_latest_report("domestic"),
        "global": repository.get_latest_report("global"),
    }


@router.get("", response_model=list[dict])
def list_reports(
    repository: Repository = Depends(get_repository),
    report_type: Literal["domestic", "global"] | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] | None = None,
    before_at: datetime | None = None,
    before_id: UUID | None = None,
):
    if (before_at is None) != (before_id is None) or (before_at and before_at.tzinfo is None):
        raise HTTPException(422, "Provide both a timezone-aware before_at and before_id")
    cursor = (before_at.isoformat(), str(before_id)) if before_at else None
    pages = iter_report_pages(repository, report_type, limit, cursor)
    first = next(pages, [])
    if limit is not None:
        return [row for page in chain([first], pages) for row in page]

    def stream_history():
        yield b"["
        separator = ""
        for page in chain([first], pages):
            chunk = json.dumps(page, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            yield (separator + chunk[1:-1]).encode()
            separator = ","
        yield b"]"

    return StreamingResponse(stream_history(), media_type="application/json")


@router.get("/{report_id}")
def get_report(report_id: str, repository: Repository = Depends(get_repository)) -> dict:
    report = repository.get_report(report_id)
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="report not found")
    report["strategies"] = repository.list_strategies(report_id)
    return report
