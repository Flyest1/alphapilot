"""Read-only price-return study of original, published BUY recommendations."""

from bisect import bisect_right
from collections import Counter
from datetime import date, time, timedelta
from math import isclose, isfinite
from statistics import mean
from zoneinfo import ZoneInfo

from app.services.backtest_metrics import estimate_round_trip_cost_pct
from app.utils.datetime import parse_iso_datetime
from app.utils.tickers import is_kr_listing_code, normalize_ticker

MARKETS = {
    "domestic": ("KR", "069500", "pykrx", ZoneInfo("Asia/Seoul"), time(9)),
    "global": ("US", "SPY", "yfinance", ZoneInfo("America/New_York"), time(9, 30)),
}


def _stamp(text):
    value = parse_iso_datetime(text)
    return value if value and value.utcoffset() is not None else None


def _positive(value):
    return type(value) in (int, float) and isfinite(value) and value > 0


def _bars(frame, provider, as_of):
    """Read source-local session dates and discard the last intraday observation."""
    if not frame or frame.get("provider") != provider:
        return {}
    observed = _stamp(frame.get("observed_at"))
    if observed is None or observed > as_of:
        return {}
    raw = frame.get("bars") or {}
    latest = frame.get("latest_session") or {}
    columns = raw.get("columns", [])
    fields = ("시가", "종가", "거래량") if provider == "pykrx" else ("Open", "Close", "Volume")
    days, rows = raw.get("index", []), raw.get("data", [])
    if len(days) != len(rows) or not days or not all(key in columns for key in fields):
        return {}
    indexes = [columns.index(key) for key in fields]
    split_index = columns.index("Stock Splits") if "Stock Splits" in columns else None
    result = {}
    try:
        dates = [date.fromisoformat(stamp[:10]) for stamp in days]
        if dates != sorted(set(dates)) or dates[-1].isoformat() != latest.get("date"):
            return {}
        for day, row in zip(dates, rows):
            if day == dates[-1] and latest.get("regular_close_elapsed") is not True:
                continue
            result[day] = tuple(row[i] for i in indexes) + (
                row[split_index] if split_index is not None else None,
            )
    except (IndexError, TypeError, ValueError):
        return {}
    return result


def _available(row):
    times = [_stamp(row.get(key)) for key in ("decision_at", "saved_at", "notified_at")]
    return max(times) if all(times) else None


def _observation(row, horizon, market, calendar, bars, occupied, cost, as_of):
    _, benchmark, provider, zone, opening = MARKETS[market]
    when = _available(row)
    if not row.get("decision_at") or not row.get("saved_at"):
        return "original", None
    if not when or when > as_of:
        return "notification", None
    symbol = row.get("symbol")
    expected = normalize_ticker(row["ticker"]).replace(".", "-")
    if (
        not symbol
        or symbol != expected
        or row.get("provider") != provider
        or is_kr_listing_code(symbol) != (market == "domestic")
    ):
        return "market", None
    low, high = row.get("low"), row.get("high")
    if not _positive(low) or not _positive(high) or low > high:
        return "range", None
    local = when.astimezone(zone)
    cutoff = local.date() if local.time() >= opening else local.date() - timedelta(days=1)
    if not calendar or calendar[0] > cutoff:
        return "benchmark", None
    index = bisect_right(calendar, cutoff)
    if index == len(calendar):
        return "followup", None
    entry = calendar[index]
    if index <= occupied.get(symbol, -1):
        return "overlap", None
    prices = bars.get(symbol, {})
    anchor_date = str(row.get("anchor_day"))[:10]
    anchor = next((bar[1] for day, bar in prices.items() if day.isoformat() == anchor_date), None)
    if not _positive(anchor) or not _positive(row.get("anchor_close")):
        return "basis", None
    if not isclose(anchor, row["anchor_close"], rel_tol=1e-6, abs_tol=1e-6):
        return "basis", None
    open_price, _, volume, _ = prices.get(entry, (None, None, None, None))
    if not _positive(open_price) or not _positive(volume):
        return "prices", None
    if not low <= open_price <= high:
        return "outside_range", None

    # Reserve on entry, even if the subsequent price series is incomplete.
    occupied[symbol] = index + horizon - 1
    sessions = calendar[index : index + horizon]
    if len(sessions) < horizon:
        return "followup", None
    if any(
        series.get(day, (None,) * 4)[3] for day in sessions for series in (prices, bars[benchmark])
    ):
        return "split", None
    closes = [prices.get(day, (None,) * 4)[1] for day in sessions]
    if not all(_positive(close) for close in closes) or not _positive(prices[sessions[-1]][2]):
        return "prices", None
    benchmark_open = bars[benchmark][entry][0]
    benchmark_close = bars[benchmark][sessions[-1]][1]
    if not _positive(benchmark_open) or not _positive(benchmark_close):
        return "benchmark", None

    gross = (closes[-1] / open_price - 1) * 100
    benchmark_return = (benchmark_close / benchmark_open - 1) * 100
    peak, drawdown = open_price, 0.0
    for close in closes:
        peak = max(peak, close)
        drawdown = min(drawdown, (close / peak - 1) * 100)
    return None, {
        "cycle_id": row["id"],
        "report_id": row["report_id"],
        "ticker": symbol,
        "decision_at": row["decision_at"],
        "saved_at": row["saved_at"],
        "notified_at": row["notified_at"],
        "entry_date": entry.isoformat(),
        "entry_price": open_price,
        "exit_date": sessions[-1].isoformat(),
        "exit_price": closes[-1],
        "gross_pct": gross,
        "net_pct": gross - cost,
        "benchmark_pct": benchmark_return,
        "excess_pp": gross - cost - benchmark_return,
        "drawdown_pct": drawdown,
    }


def buy_scorecard(evidence, settings):
    as_of = _stamp(evidence["as_of"])
    groups = []
    for market, (code, benchmark, provider, _, _) in MARKETS.items():
        rows = [r for r in evidence["decisions"] if r["report_type"] == market]
        rows.sort(key=lambda r: (_available(r) or as_of, r["id"]))
        symbols = {r.get("symbol") for r in rows} | {benchmark}
        bars = {s: _bars(evidence["frames"].get(s), provider, as_of) for s in symbols}
        calendar = sorted(bars[benchmark])
        costs = estimate_round_trip_cost_pct(
            action="BUY",
            market=code,
            fee_rate_pct=settings.fee_rate_pct,
            kr_tax_rate_pct=settings.kr_tax_rate_pct,
            fx_spread_pct=settings.fx_spread_pct,
        )
        for horizon in (5, 20):
            excluded, occupied, trades = Counter(), {}, []
            for row in rows:
                reason, sample = _observation(
                    row, horizon, market, calendar, bars, occupied, costs["total_cost_pct"], as_of
                )
                if reason:
                    excluded[reason] += 1
                else:
                    trades.append(sample)
            means = {
                k: mean(t[k] for t in trades) if trades else None
                for k in ("net_pct", "benchmark_pct", "excess_pp")
            }
            groups.append(
                {
                    "market": code,
                    "benchmark": benchmark,
                    "sessions": horizon,
                    "total": len(rows),
                    "evaluated": len(trades),
                    "excluded": dict(excluded),
                    "costs": costs,
                    **means,
                    "positive_net_pct": (
                        (100 * sum(t["net_pct"] > 0 for t in trades) / len(trades))
                        if trades
                        else None
                    ),
                    "worst_drawdown_pct": min((t["drawdown_pct"] for t in trades), default=None),
                    "trades": list(reversed(trades)),
                }
            )
    return {
        "policy_version": "published_buy_open_v1",
        "research_only": True,
        "as_of": evidence["as_of"],
        "since": evidence["since"],
        "groups": groups,
    }
