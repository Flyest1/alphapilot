from configparser import ConfigParser
from datetime import datetime
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.api import system

ORACLE = Path(__file__).resolve().parents[3] / "deploy" / "oracle"
spec = spec_from_file_location("submit_report", ORACLE / "submit_report.py")
submit = module_from_spec(spec)
spec.loader.exec_module(submit)


@pytest.mark.parametrize("market", ["domestic", "global"])
def test_installed_timer_matches_status_slot(market, monkeypatch):
    unit = ConfigParser()
    unit.read(ORACLE / f"alphapilot-report-{market}.timer")
    weekdays, dates, at, zone = unit["Timer"]["OnCalendar"].split()
    assert (weekdays, dates) == ("Mon..Fri", "*-*-*")
    assert unit["Timer"]["Unit"] == f"alphapilot-report@{market}.service"
    from app.db.supabase_client import InMemoryRepository
    from app.main import create_app
    from fastapi.testclient import TestClient

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 7, 6, 23, 30, tzinfo=system.KST).astimezone(tz)

    monkeypatch.setattr(system, "datetime", Clock)
    client = TestClient(create_app(repository=InMemoryRepository()))
    data = client.get(
        "/api/system/status", headers={"Authorization": "Bearer test-api-token"}
    ).json()
    slot = datetime.fromisoformat(data["scheduler"][market]["last_expected_at"])
    assert slot.astimezone(ZoneInfo(zone)).strftime("%H:%M:%S") == at


@pytest.mark.parametrize(
    "statuses,requests,success",
    [
        ([503, 200, 202], ["GET", "GET", "POST"], True),
        ([503] * 6, ["GET"] * 6, False),
        ([200, 503], ["GET", "POST"], False),
    ],
)
def test_submit_retries_only_readiness(monkeypatch, statuses, requests, success):
    responses = iter(statuses)
    seen = []

    class Connection:
        def __init__(self, host, port, timeout):
            assert (host, port) == ("127.0.0.1", 8000)

        def request(self, method, path, headers=None):
            seen.append(method)
            if method == "POST":
                assert path == "/api/reports/global/generate"
                assert headers == {"Authorization": "Bearer test-scheduler"}
            else:
                assert path == "/health"

        def getresponse(self):
            body = BytesIO(b'{"job_id":"test-job"}')
            body.status = next(responses)
            return body

        def close(self):
            pass

    monkeypatch.setenv("SCHEDULER_SECRET", "test-scheduler")
    monkeypatch.setattr(submit, "HTTPConnection", Connection)
    monkeypatch.setattr(submit, "sleep", lambda _: None)
    if success:
        submit.submit_report("global")
    else:
        with pytest.raises(RuntimeError):
            submit.submit_report("global")
    assert seen == requests
