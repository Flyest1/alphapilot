from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from app.db.supabase_client import InMemoryRepository
from app.main import create_app


def client_for(repository):
    return TestClient(
        create_app(repository=repository), headers={"Authorization": "Bearer test-api-token"}
    )


def test_dashboard_performance_preserves_first_match_including_orphaned_logs():
    repo = InMemoryRepository()
    report_id = str(uuid4())
    repo.create_report(
        {"id": report_id, "content": {"asset_strategies": [{"ticker": "A", "action": "BUY"}]}}
    )
    linked = repo.create_strategy({"report_id": report_id})["id"]
    other = repo.create_strategy({"report_id": str(uuid4())})["id"]
    for strategy_id, ticker, action, value in [
        (linked, "A", "BUY", 1),
        (None, "A", "BUY", None),
        (linked, "A", "SELL", 3),
        (None, "B", "BUY", 4),
        (other, "A", "BUY", 5),
    ]:
        repo.create_performance_log(
            {
                "ticker": ticker,
                "action": action,
                "strategy_id": strategy_id,
                "return_after_1d": value,
            }
        )
    client = client_for(repo)
    assert len(client.get("/api/performance-logs").json()) == 5
    assert client.get("/api/performance-logs", params={"report_id": report_id}).json() == [
        {
            "ticker": "A",
            "action": "BUY",
            "return_after_1d": None,
            "return_after_5d": None,
            "return_after_20d": None,
        }
    ]
    assert client.get("/api/performance-logs", params={"report_id": str(uuid4())}).json() == []
    assert client.get("/api/performance-logs?report_id=bad").status_code == 422


def test_dashboard_alerts_preserve_recent_closes_and_three_item_limit():
    repo = InMemoryRepository()
    now = datetime.now(timezone.utc)
    for i, (status, age) in enumerate(
        [
            ("active", 0),
            ("hit_stop", 8),
            ("hit_target", 3),
            ("hit_target", 2),
            ("hit_stop", 1),
            ("hit_stop", 4),
            ("expired", 0),
        ]
    ):
        repo.create_recommendation_cycle(
            {
                "id": str(i),
                "ticker": "A",
                "status": status,
                "closed_at": (now - timedelta(days=age)).isoformat(),
            }
        )
    client = client_for(repo)
    assert len(client.get("/api/recommendation-cycles").json()) == 7
    rows = client.get("/api/recommendation-cycles?recent_hits=true").json()
    assert [r["id"] for r in rows] == ["4", "3", "2"]
    assert all(set(r) == {"id", "ticker", "status", "closed_at"} for r in rows)
