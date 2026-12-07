from copy import deepcopy
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.services.buy_scorecard import buy_scorecard

SETTINGS = SimpleNamespace(fee_rate_pct=0.1, kr_tax_rate_pct=0.2, fx_spread_pct=0.1)


def evidence():
    days = [
        (date(2026, 10, 29) + timedelta(days=i)).isoformat()
        for i in range(36)
        if (date(2026, 10, 29) + timedelta(days=i)).weekday() < 5
    ]
    frame = {
        "provider": "yfinance",
        "observed_at": "2026-12-04T12:00:00Z",
        "latest_session": {"date": days[-1], "regular_close_elapsed": True},
        "bars": {
            "index": days,
            "columns": ["Open", "Close", "Volume"],
            "data": [[100, 100 + i, 20] for i in range(len(days))],
        },
    }
    base = {
        "id": "a",
        "report_id": "report1",
        "ticker": "AAA",
        "symbol": "AAA",
        "provider": "yfinance",
        "report_type": "global",
        "decision_at": "2026-10-30T13:00:00Z",
        "saved_at": "2026-10-30T13:05:00Z",
        "notified_at": "2026-10-30T13:30:01Z",
        "anchor_day": days[0],
        "anchor_close": 100,
        "low": 99,
        "high": 101,
    }
    bench = deepcopy(frame)
    bench["bars"]["data"] = [[200, 202, 2000] for _ in days]
    return {
        "since": "2026-09-06T12:00:00Z",
        "as_of": "2026-12-05T12:00:00Z",
        "decisions": [base],
        "frames": {"AAA": frame, "SPY": bench},
    }


def test_late_receipt_weekend_dst_costs_and_matching_dates():
    data = evidence()
    row = data["decisions"][0]
    data["decisions"].append({**row, "id": "b", "notified_at": "2026-11-02T14:25:00Z"})
    data["frames"]["AAA"]["bars"]["data"][3][1] = 90
    five, twenty = buy_scorecard(data, SETTINGS)["groups"][2:]
    for group in (five, twenty):
        assert group["excluded"] == {"overlap": 1}
        assert group["evaluated"] == 1
    trade = five["trades"][0]
    assert (trade["entry_date"], trade["exit_date"]) == ("2026-11-02", "2026-11-06")
    assert twenty["trades"][0]["exit_date"] == "2026-11-27"
    assert five["net_pct"] == pytest.approx(6 - 0.65)
    assert five["excess_pp"] == pytest.approx(6 - 0.65 - 1)
    assert five["worst_drawdown_pct"] == pytest.approx((90 / 102 - 1) * 100)


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("anchor_close", 75, "basis"),
        ("notified_at", None, "notification"),
        ("high", 99, "outside_range"),
        ("saved_at", None, "original"),
        ("symbol", "OTHER", "market"),
    ],
)
def test_unusable_evidence_never_looks_like_zero_return(field, value, reason):
    data = evidence()
    data["decisions"][0][field] = value
    five = buy_scorecard(data, SETTINGS)["groups"][2]
    assert five["excluded"] == {reason: 1}
    assert five["evaluated"] == 0
    assert five["net_pct"] is None


def test_missing_mid_horizon_price_does_not_release_open_position():
    data = evidence()
    data["frames"]["AAA"]["bars"]["data"][4][1] = None
    data["decisions"].append({**data["decisions"][0], "id": "b"})
    assert buy_scorecard(data, SETTINGS)["groups"][2]["excluded"] == {"prices": 1, "overlap": 1}


def test_partial_benchmark_day_never_used_as_exit():
    data = evidence()
    partial = data["frames"]["SPY"]
    partial["bars"]["index"] = partial["bars"]["index"][:7]
    partial["bars"]["data"] = partial["bars"]["data"][:7]
    partial["latest_session"] = {"date": "2026-11-06", "regular_close_elapsed": False}
    assert buy_scorecard(data, SETTINGS)["groups"][2]["excluded"] == {"followup": 1}


def test_disclosed_split_in_holding_window_is_excluded():
    data = evidence()
    bars = data["frames"]["AAA"]["bars"]
    bars["columns"].append("Stock Splits")
    for i, row in enumerate(bars["data"]):
        row.append(2 if i == 4 else 0)
    assert buy_scorecard(data, SETTINGS)["groups"][2]["excluded"] == {"split": 1}
