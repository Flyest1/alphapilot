from uuid import UUID
from types import SimpleNamespace

from fastapi.testclient import TestClient
import httpx
from postgrest import SyncPostgrestClient

from app.db.supabase_client import InMemoryRepository, SupabaseRepository
from app.main import create_app
from app.services.portfolio_service import PortfolioService


def test_report_list_keeps_display_data_but_details_keep_full_input_snapshot():
    repository = InMemoryRepository()
    inputs = {
        "ai_generation": {"mode": "ai_narrative"},
        "tickers": {"AAPL": {"provider": "yfinance", "price_lineage": {"raw_daily_bars": [1]}}},
        "news_context": {"status": "ok"},
    }
    report = repository.create_report(
        {
            "report_type": "global",
            "title": "Report",
            "summary": "Summary",
            "content": {"asset_strategies": []},
            "report_inputs": inputs,
        }
    )
    client = TestClient(create_app(repository=repository))
    headers = {"Authorization": "Bearer test-api-token"}

    summary = client.get("/api/reports", headers=headers).json()[0]
    detail = client.get(f"/api/reports/{report['id']}", headers=headers).json()
    latest = client.get("/api/reports/latest", headers=headers).json()["global"]

    assert summary["content"] == report["content"]
    assert summary["report_inputs"] == {"ai_generation": {"mode": "ai_narrative"}}
    assert detail["report_inputs"] == inputs
    assert latest["report_inputs"] == inputs
    assert repository.get_report(report["id"])["report_inputs"] == inputs


def test_supabase_report_list_avoids_heavy_snapshot_projection_and_keeps_all_pages():
    rows = [
        {
            "id": str(index),
            "report_type": "global",
            "title": "Report",
            "summary": "Summary",
            "created_at": "2026-11-13",
            "content": {"asset_strategies": []},
            "ai_generation": {"mode": "technical_only"},
        }
        for index in reversed(range(3))
    ]

    def handle(request):
        assert request.method == "GET"
        projection = request.url.params["select"]
        if projection == "*":
            return httpx.Response(
                500,
                json={
                    "code": "57014",
                    "message": "statement timeout",
                    "details": None,
                    "hint": None,
                },
            )
        assert set(projection.split(",")) == {
            "id",
            "report_type",
            "title",
            "summary",
            "content",
            "created_at",
            "ai_generation:report_inputs->ai_generation",
        }
        assert request.url.params["order"] == "created_at.desc,id.desc"
        cursor = request.url.params.get("or")
        remaining = rows
        if cursor:
            row_id = cursor.split("id.lt.")[1].rstrip(")")
            assert (
                cursor == f"(created_at.lt.2026-11-13,and(created_at.eq.2026-11-13,id.lt.{row_id}))"
            )
            remaining = [row for row in rows if row["id"] < row_id]
        # A server-side row cap below the requested page size must not hide history.
        return httpx.Response(200, json=remaining[:2])

    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        postgrest = SyncPostgrestClient("https://example.test/rest/v1", http_client=http_client)
        repository = SupabaseRepository(client=SimpleNamespace(table=postgrest.from_))
        result = repository.list_reports()

    assert [row["id"] for row in result] == ["2", "1", "0"]
    assert all(
        row["report_inputs"] == {"ai_generation": {"mode": "technical_only"}} for row in result
    )
    assert all("ai_generation" not in row for row in result)


def test_history_pages_use_market_and_stable_cursor_while_new_reports_arrive():
    repository = InMemoryRepository()
    stamp = "2026-11-13T00:00:00+00:00"

    def add(index, market):
        return repository.create_report(
            {"id": str(UUID(int=index)), "report_type": market, "created_at": stamp}
        )

    for index in range(1, 6):
        add(index, "domestic" if index != 3 else "global")
    client = TestClient(create_app(repository=repository))
    client.headers.update({"Authorization": "Bearer test-api-token"})
    market = {"report_type": "domestic"}
    history = client.get("/api/reports", params=market).json()
    first = client.get("/api/reports", params={**market, "limit": 2}).json()
    cursor = {"before_at": stamp, "before_id": first[-1]["id"]}
    add(6, "domestic")
    second = client.get("/api/reports", params={**market, **cursor, "limit": 2}).json()
    assert first + second == history
    assert [row["id"] for row in history] == [str(UUID(int=i)) for i in (5, 4, 2, 1)]
    for invalid in [
        {"before_at": stamp},
        {"before_id": first[0]["id"]},
        {**cursor, "before_at": "2026-11-13T00:00:00"},
        {"limit": 0},
    ]:
        assert client.get("/api/reports", params=invalid).status_code == 422


def test_portfolio_summary_reads_only_latest_summary_text_including_legacy_fallback():
    # Use the actual PostgREST query builder to guard against selecting raw snapshots again.
    def handle(request):
        assert (
            request.url.params["select"]
            == "summary,market_summary_text:content->market_summary->>summary"
        )
        assert request.url.params["limit"] == "1"
        assert request.url.params["order"] == "created_at.desc,id.desc"
        return httpx.Response(200, json=[{"summary": "", "market_summary_text": "legacy summary"}])

    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        client = SyncPostgrestClient("https://example.test/rest/v1", http_client=http_client)
        repo = SupabaseRepository(client=SimpleNamespace(table=client.from_))
        assert repo.get_latest_report_summary() == "legacy summary"

    local = InMemoryRepository()
    assert PortfolioService(local).get_summary().latest_report_summary is None
    local.create_report(
        {
            "created_at": "2026-11-01T12:00:00Z",
            "summary": "",
            "content": {"market_summary": {"summary": "fallback"}},
        }
    )
    assert PortfolioService(local).get_summary().latest_report_summary == "fallback"
    local.create_report(
        {
            "created_at": "2026-11-02T12:00:00Z",
            "summary": "preferred",
            "content": {"market_summary": {"summary": "other"}},
        }
    )
    assert PortfolioService(local).get_summary().latest_report_summary == "preferred"


def test_portfolio_overview_uses_one_read_only_request():
    def handle(request):
        assert request.method == "GET"
        assert request.url.path == "/rest/v1/rpc/portfolio_overview_inputs"
        return httpx.Response(
            200, json=[{"settings_row": None, "asset_rows": [], "latest_summary": None}]
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as http_client:
        client = SyncPostgrestClient("https://example.test/rest/v1", http_client=http_client)
        repo = SupabaseRepository(client=SimpleNamespace(rpc=client.rpc))
        assert repo.get_portfolio_overview_inputs() == (None, [], None)
