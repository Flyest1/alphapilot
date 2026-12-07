from datetime import datetime, timezone

import pandas as pd
import pytest

from app.db.supabase_client import InMemoryRepository
from app.services.portfolio_service import PortfolioService
from app.services.market_data_service import MarketDataService


class FakeYf:
    def __init__(self):
        self.calls = 0
        index = pd.date_range("2026-06-01", periods=5, freq="B")
        self.frame = pd.DataFrame(
            {
                "Open": [1, 2, 3, 4, 5],
                "High": [2, 3, 4, 5, 6],
                "Low": [0, 1, 2, 3, 4],
                "Close": [1.5, 2.5, 3.5, 4.5, 5.5],
                "Volume": [10, 20, 30, 40, 50],
            },
            index=index,
        )

    def Ticker(self, _symbol):
        self.calls += 1
        fake = self

        class _Ticker:
            def history(self, **_kwargs):
                return fake.frame

        return _Ticker()


def build_service(repo, yf):
    return MarketDataService(
        yf_module=yf,
        now_provider=lambda: datetime(2026, 6, 5, tzinfo=timezone.utc),
        repository=repo,
    )


def test_persistent_cache_avoids_refetch_after_cold_start():
    repo = InMemoryRepository()
    yf = FakeYf()

    first = build_service(repo, yf).fetch_price_history("US", "AAPL")
    assert yf.calls == 1
    assert not first.is_stale

    # 새 서비스 인스턴스 = 콜드스타트 후 프로세스. 같은 날 조회는 영속 캐시를 사용한다.
    second = build_service(repo, yf).fetch_price_history("US", "AAPL")

    assert yf.calls == 1
    assert second.current_price == first.current_price
    assert second.provider == first.provider
    assert list(second.dataframe.columns) == list(first.dataframe.columns)
    assert len(second.dataframe) == len(first.dataframe)


def test_fetch_works_without_repository():
    yf = FakeYf()
    service = MarketDataService(
        yf_module=yf,
        now_provider=lambda: datetime(2026, 6, 5, tzinfo=timezone.utc),
    )

    result = service.fetch_price_history("US", "AAPL")

    assert result.current_price == 5.5


def test_price_lineage_survives_cache_without_becoming_a_new_observation():
    repo, yf = InMemoryRepository(), FakeYf()
    yf.frame["Adj Close"] = yf.frame["Close"] / 2
    yf.frame["Dividends"] = [0, 0, 1, 0, 0]
    yf.frame["Stock Splits"] = [0, 0, 0, 2, 0]
    first = build_service(repo, yf).fetch_price_history("US", "AAPL")
    second = build_service(repo, yf).fetch_price_history("US", "AAPL")
    assert first.price_lineage == second.price_lineage
    assert first.price_lineage["request_options"]["auto_adjust"] is False
    assert "Dividends" in first.price_lineage["raw_daily_bars"]["columns"]
    assert "Adj Close" in first.price_lineage["raw_daily_bars"]["columns"]
    assert len(first.price_lineage["source_sha256"]) == 64
    assert list(first.dataframe.columns) == ["open", "high", "low", "close", "volume"]
    assert yf.calls == 1


def test_legacy_cache_does_not_invent_price_lineage():
    repo, yf = InMemoryRepository(), FakeYf()
    service = build_service(repo, yf)
    service.fetch_price_history("US", "AAPL")
    key = "US:AAPL:180:2:2026-06-05"
    row = repo.get_market_data_cache(key)
    row["payload"].pop("price_lineage", None)
    repo.upsert_market_data_cache(key, row["payload"])
    result = build_service(repo, yf).fetch_price_history("US", "AAPL")
    assert result.price_lineage == {}
    assert yf.calls == 1


@pytest.mark.parametrize(
    ("date_format", "numeric_strings"), [("iso", False), ("epoch", False), ("iso", True)]
)
def test_portfolio_close_frame_matches_full_reader_for_daily_change_and_chart(
    date_format, numeric_strings
):
    dates = pd.date_range("2026-03-01", periods=45, tz="America/New_York")
    source = pd.DataFrame(
        {"volume": range(45), "close": [0.0000051234 + i / 7 for i in range(45)]}, index=dates
    )
    if numeric_strings:
        source["close"] = source["close"].astype(str)
    payload = {"frame": source.to_json(orient="split", date_format=date_format)}
    full = MarketDataService._deserialize_price_history(payload)
    projected = MarketDataService._deserialize_price_history(payload, portfolio_only=True)

    pd.testing.assert_frame_equal(
        projected.dataframe, full.dataframe[["close"]].tail(35), check_exact=True
    )


def test_regular_close_elapsed_is_not_finality_certification():
    yf = FakeYf()
    service = MarketDataService(
        yf_module=yf, now_provider=lambda: datetime(2026, 6, 5, 19, tzinfo=timezone.utc)
    )
    early = service.fetch_price_history("US", "AAPL").price_lineage["latest_session"]
    assert early["regular_close_elapsed"] is False
    late = (
        MarketDataService(
            yf_module=yf, now_provider=lambda: datetime(2026, 6, 5, 21, tzinfo=timezone.utc)
        )
        .fetch_price_history("US", "AAPL")
        .price_lineage["latest_session"]
    )
    assert late["regular_close_elapsed"] is True
    assert late["provider_finality_verified"] is False
    assert late["exchange_calendar_verified"] is False


def test_cold_portfolio_batches_held_quotes_and_keeps_report_lineage_separate(monkeypatch):
    repo, yf = InMemoryRepository(), FakeYf()
    initial = build_service(repo, yf)
    original = initial.fetch_price_history("US", "BRK.B")
    for market, ticker, quantity in [
        ("US", "BRK.B", 1),
        ("US", "BRK-B", 2),
        ("US", "NEW", 1),
        ("CASH", "USD", 10),
        ("US", "SOLD", 0),
    ]:
        repo.create_asset(
            dict(market=market, ticker=ticker, name=ticker, quantity=quantity, avg_price=1)
        )
    singles, batches = [], []
    old_read = repo.get_market_data_cache
    read_many = repo.get_portfolio_price_rows

    def single(key):
        singles.append(key)
        return old_read(key)

    def batch(keys, **kwargs):
        batches.append(keys)
        return read_many(keys, **kwargs)

    monkeypatch.setattr(repo, "get_market_data_cache", single)
    monkeypatch.setattr(repo, "get_portfolio_price_rows", batch)
    cold = build_service(repo, yf)
    monkeypatch.setattr(cold, "fetch_usd_krw_rate", lambda fallback: fallback)
    summary = PortfolioService(repo, cold).get_summary()
    assert summary.valued_asset_count == 4
    assert batches == [["US:BRK-B:180:2:2026-06-05", "US:NEW:180:2:2026-06-05"]]
    assert "US:BRK-B:180:2:2026-06-05" not in singles
    assert yf.calls == 2
    quote = cold.fetch_portfolio_price("US", "BRK.B")
    assert quote.price_lineage == {}
    assert list(quote.dataframe.columns) == ["close"]
    assert PortfolioService(repo, cold).get_summary() == summary
    assert len(batches) == 1
    restored = cold.fetch_price_history("US", "BRK.B")
    pd.testing.assert_frame_equal(
        original.dataframe, restored.dataframe, check_freq=False, check_dtype=False
    )
    assert restored.price_lineage == original.price_lineage
    assert cold.fetch_portfolio_price("US", "BRK.B") is restored
    assert PortfolioService(repo, cold).get_summary() == summary
    assert len(batches) == 1


def test_failed_batch_still_uses_individual_persistent_quotes(monkeypatch):
    repo, yf = InMemoryRepository(), FakeYf()
    saved = build_service(repo, yf).fetch_price_history("US", "AAPL")
    service = build_service(repo, yf)

    def failed_batch(_keys, **kwargs):
        raise TimeoutError("batch unavailable")

    monkeypatch.setattr(repo, "get_portfolio_price_rows", failed_batch)
    service.preload_portfolio_prices([{"market": "US", "ticker": "AAPL"}])
    recovered = service.fetch_price_history("US", "AAPL")
    assert recovered.price_lineage == saved.price_lineage
    assert recovered.current_price == saved.current_price
    assert yf.calls == 1


def test_daily_cache_can_upgrade_to_full_chart_history_without_provider_calls(monkeypatch):
    repo, yf = InMemoryRepository(), FakeYf()
    asset = {"market": "US", "ticker": "AAPL"}
    build_service(repo, yf).fetch_price_history("US", "AAPL")
    cold = build_service(repo, yf)
    read = repo.get_portfolio_price_rows
    modes = []

    def projected(keys, *, daily_only):
        import json

        modes.append(daily_only)
        rows = read(keys)
        if daily_only:
            for row in rows:
                frame = json.loads(row["frame"])
                for key in ("data", "index"):
                    frame[key] = frame[key][-2:]
                row["frame"] = json.dumps(frame)
        return rows

    monkeypatch.setattr(repo, "get_portfolio_price_rows", projected)
    for daily in [True, True, False, True]:
        cold.preload_portfolio_prices([asset], daily_only=daily)
        result = cold.fetch_portfolio_price("US", "AAPL", daily_only=daily)
        assert list(result.dataframe.close.tail(2)) == [4.5, 5.5]
        if not daily:
            assert len(result.dataframe) == 5
    assert modes == [True, False]
    assert yf.calls == 1


def test_daily_batch_matches_each_history_frame_and_isolates_invalid_rows():
    import json

    dates = ["2026-06-04T20:00:00.000Z", "2026-06-05T20:00:00.000Z"]
    rows = [
        {
            "cache_key": key,
            "frame": json.dumps({"columns": ["close"], "data": values, "index": dates}),
        }
        for key, values in [
            ("integer", [[7], [12]]),
            ("decimal", [[1375.0101234567], [0.1000000001]]),
            ("legacy", [["1.233"], ["2.345"]]),
        ]
    ]
    frames = MarketDataService._daily_close_frames([*rows, {"cache_key": "bad", "frame": "{"}])
    assert set(frames) == {"integer", "decimal"}
    for row in rows[:2]:
        pd.testing.assert_frame_equal(
            frames[row["cache_key"]],
            MarketDataService._portfolio_close_frame(row["frame"]),
            check_exact=True,
        )


@pytest.mark.parametrize("probe_fails", [False, True])
def test_fx_startup_probe_never_supplies_the_valuation_rate(probe_fails):
    class FxProvider:
        calls = []

        def Ticker(self, symbol):
            assert symbol == "KRW=X"
            return self

        def history(self, **options):
            self.calls.append(options)
            if options["period"] == "1d" and probe_fails:
                raise TimeoutError()
            value = 1000 if options["period"] == "1d" else 1311
            return pd.DataFrame(
                {k: [value] for k in ["Open", "High", "Low", "Close"]},
                index=pd.to_datetime(["2026-12-07"]),
            )

    provider = FxProvider()
    market = MarketDataService(yf_module=provider)
    market.prepare_yfinance()
    assert market.fetch_usd_krw_rate(1400) == 1311
    assert provider.calls == [
        {"period": "1d", "auto_adjust": False, "timeout": 3},
        {"period": "5d", "auto_adjust": False},
    ]


def test_cold_price_reads_finish_before_fx_save_and_last_batch_decoding(monkeypatch):
    repo = InMemoryRepository()
    market = build_service(repo, FakeYf())
    events = []

    def read(keys, *, daily_only):
        events.append(("read", len(keys)))
        return []

    def decode(rows):
        events.append(("decode", len(rows)))
        return {}

    monkeypatch.setattr(repo, "get_portfolio_price_rows", read)
    monkeypatch.setattr(market, "_daily_close_frames", decode)
    monkeypatch.setattr("app.services.market_data_service.PORTFOLIO_PRICE_BATCH_SIZE", 1)
    market.preload_portfolio_prices(
        [{"market": "US", "ticker": symbol} for symbol in ("AAPL", "MSFT")],
        daily_only=True,
        after_price_read=lambda: events.append(("save", 0)),
    )
    assert events == [("read", 1), ("decode", 0), ("read", 1), ("save", 0), ("decode", 0)]


def test_cold_overview_closes_skip_only_matching_daily_cache_reads(monkeypatch):
    repo, yf = InMemoryRepository(), FakeYf()
    seed = build_service(repo, yf)
    assets = [{"market": "US", "ticker": ticker} for ticker in ("AAPL", "MSFT")]
    for asset in assets:
        seed.fetch_price_history(asset["market"], asset["ticker"])
    service = build_service(repo, yf)
    keys = [
        service._persistent_cache_key(service._price_cache_key("US", a["ticker"], 180, 2))
        for a in assets
    ]
    read = repo.get_portfolio_price_rows
    rows = read(keys, daily_only=True)
    loads = []

    def track(keys, *, daily_only):
        loads.append((keys, daily_only))
        return read(keys, daily_only=daily_only)

    monkeypatch.setattr(repo, "get_portfolio_price_rows", track)
    assert service.cold_portfolio_cache_date
    service.preload_portfolio_prices(assets, daily_only=True, prefetched_daily_rows=[rows[0]])
    assert loads == [([key for key in keys if key != rows[0]["cache_key"]], True)]
    assert service.cold_portfolio_cache_date is None
    service.preload_portfolio_prices(assets, daily_only=False, prefetched_daily_rows=rows)
    assert loads[-1] == (keys, False)
