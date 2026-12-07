from threading import Event
from types import SimpleNamespace

import pandas as pd

from app.db.supabase_client import InMemoryRepository
from app.services.benchmark_service import BenchmarkService
from app.services.portfolio_service import PortfolioService


class FakeMarketData:
    def fetch_usd_krw_rate(self, fallback=None):
        return fallback

    def fetch_price_history(self, market, ticker):
        prices = {"005930": 120, "AAPL": 80}
        previous = {"005930": 110, "AAPL": 75}
        return SimpleNamespace(
            is_stale=False,
            current_price=prices[ticker],
            dataframe=pd.DataFrame(
                {"close": [previous[ticker], prices[ticker]]},
                index=pd.date_range("2026-05-20", periods=2, freq="B"),
            ),
        )


def test_portfolio_summary_calculates_values_and_returns():
    repo = InMemoryRepository()
    repo.create_asset(
        {
            "market": "KR",
            "ticker": "005930",
            "name": "Samsung",
            "quantity": 2,
            "avg_price": 100,
            "currency": "KRW",
        }
    )
    repo.create_asset(
        {
            "market": "CASH",
            "ticker": "KRW",
            "name": "Cash",
            "quantity": 1000,
            "avg_price": 1,
            "currency": "KRW",
        }
    )
    repo.create_asset(
        {
            "market": "US",
            "ticker": "AAPL",
            "name": "Apple",
            "quantity": 1,
            "avg_price": 100,
            "currency": "USD",
        }
    )
    repo.create_asset(
        {
            "market": "CASH",
            "ticker": "USD",
            "name": "USD Cash",
            "quantity": 1,
            "avg_price": 50,
            "currency": "USD",
        }
    )
    repo.upsert_settings({"usd_krw_rate": 1400})

    summary = PortfolioService(repo, FakeMarketData()).get_summary()

    assert summary.total_market_value == 183240
    assert summary.total_cost == 211200
    assert summary.total_profit_loss == -27960
    assert summary.daily_profit_loss == 7020
    assert summary.daily_return_rate == 3.98
    assert summary.domestic_value == 240
    assert summary.global_value == 112000
    assert summary.cash_value == 71000
    assert summary.usd_krw_rate == 1400
    assert summary.asset_allocation[0]["weight"] > 0
    assert (
        next(row for row in summary.asset_returns if row["ticker"] == "AAPL")["market_value"]
        == 112000
    )
    assert (
        next(row for row in summary.daily_asset_changes if row["ticker"] == "AAPL")[
            "daily_profit_loss"
        ]
        == 7000
    )
    assert len(summary.value_history) == 2
    assert summary.value_history[-1]["total_market_value"] == summary.total_market_value
    assert summary.value_history[-1]["daily_profit_loss"] == summary.daily_profit_loss


def test_portfolio_summary_excludes_zero_quantity_assets():
    repo = InMemoryRepository()
    repo.create_asset(
        {
            "source": "toss_api",
            "external_provider": "toss_invest",
            "external_account_id": "1",
            "external_asset_key": "US:MSFT",
            "market": "US",
            "ticker": "MSFT",
            "name": "Microsoft",
            "quantity": 0,
            "avg_price": 300,
            "currency": "USD",
        }
    )

    summary = PortfolioService(repo, FakeMarketData()).get_summary()

    assert summary.asset_allocation == []
    assert summary.asset_returns == []


def test_portfolio_summary_prefers_saved_snapshots_for_value_history(monkeypatch):
    repo = InMemoryRepository()
    repo.create_asset(
        {
            "market": "CASH",
            "ticker": "KRW",
            "name": "Cash",
            "quantity": 1000,
            "avg_price": 1,
            "currency": "KRW",
        }
    )
    repo.create_portfolio_snapshot(
        {
            "report_type": "domestic",
            "snapshot_date": "2026-05-20",
            "total_market_value": 1000,
        }
    )
    repo.create_portfolio_snapshot(
        {
            "report_type": "global",
            "snapshot_date": "2026-05-21",
            "total_market_value": 1200,
        }
    )

    def unexpected_price_history(*args):
        raise AssertionError("Historical closes are only needed for the fallback chart")

    monkeypatch.setattr(PortfolioService, "_value_history_source", unexpected_price_history)
    summary = PortfolioService(repo, None).get_summary()

    assert len(summary.value_history) == 2
    assert summary.value_history[-1]["source"] == "snapshot"
    assert summary.value_history[-1]["daily_profit_loss"] == 200


def test_portfolio_summary_reads_settings_prices_and_snapshots_while_waiting_for_fx():
    fx_started = Event()
    prices_ready = Event()
    snapshots_ready = Event()

    class TimedRepository(InMemoryRepository):
        settings_reads = 0

        def get_settings(self):
            assert fx_started.wait(timeout=3)
            self.settings_reads += 1
            return super().get_settings()

        def list_portfolio_snapshots(self, **kwargs):
            assert fx_started.wait(timeout=3)
            snapshots_ready.set()
            return super().list_portfolio_snapshots(**kwargs)

    class FxMarketData(FakeMarketData):
        def fetch_usd_krw_rate(self, fallback=None):
            fx_started.set()
            assert prices_ready.wait(timeout=3)
            return 1388.123456

        def preload_portfolio_prices(self, assets, *, daily_only, after_price_read):
            assert fx_started.wait(timeout=3)
            assert snapshots_ready.is_set()
            prices_ready.set()

    repo = TimedRepository()
    repo.upsert_settings({"usd_krw_rate": 1400})

    summary = PortfolioService(repo, FxMarketData()).get_summary()

    assert summary.usd_krw_rate == 1388.1235
    assert repo.settings_reads == 1
    assert repo.get_settings()["usd_krw_rate"] == 1388.1235


def test_portfolio_summary_uses_stored_rate_when_fx_lookup_fails():
    class UnavailableFx(FakeMarketData):
        def fetch_usd_krw_rate(self, fallback=None):
            raise TimeoutError("FX provider timed out")

    repo = InMemoryRepository()
    repo.upsert_settings({"usd_krw_rate": 1375})
    summary = PortfolioService(repo, UnavailableFx()).get_summary()

    assert summary.usd_krw_rate == 1375
    assert repo.get_settings()["usd_krw_rate"] == 1375


def test_portfolio_snapshot_uses_current_summary_without_ai():
    repo = InMemoryRepository()
    repo.create_asset(
        {
            "market": "CASH",
            "ticker": "KRW",
            "name": "Cash",
            "quantity": 1000,
            "avg_price": 1,
            "currency": "KRW",
        }
    )

    result = PortfolioService(repo, None).create_snapshot()

    assert result["summary"]["total_market_value"] == 1000
    assert result["snapshot"]["report_type"] == "manual"
    assert repo.list_portfolio_snapshots()[0]["total_market_value"] == 1000


def test_benchmark_service_returns_index_actual_and_alphapilot_series():
    class BenchmarkMarketData:
        def fetch_major_indices(self, report_type, lookback_days, stale_data_business_days):
            labels = ["KOSPI", "KOSDAQ"] if report_type == "domestic" else ["S&P 500", "NASDAQ"]
            return {
                label: SimpleNamespace(
                    dataframe=pd.DataFrame(
                        {"close": [100, 105]},
                        index=pd.date_range("2026-05-20", periods=2, freq="B"),
                    )
                )
                for label in labels
            }

        def fetch_price_history(
            self, market, ticker, lookback_days=180, stale_data_business_days=2
        ):
            return SimpleNamespace(
                dataframe=pd.DataFrame(
                    {"close": [10, 12]},
                    index=pd.date_range("2026-05-20", periods=2, freq="B"),
                )
            )

    repo = InMemoryRepository()
    repo.create_portfolio_snapshot(
        {"snapshot_date": "2026-05-20", "report_type": "manual", "total_market_value": 1000}
    )
    repo.create_portfolio_snapshot(
        {"snapshot_date": "2026-05-21", "report_type": "manual", "total_market_value": 1100}
    )
    repo.create_recommendation_cycle(
        {
            "ticker": "AAPL",
            "name": "Apple",
            "action": "BUY",
            "report_type": "global",
            "horizon": "medium",
            "reference_price": 10,
            "started_at": "2026-05-20T00:00:00+00:00",
        }
    )

    result = BenchmarkService(repo, BenchmarkMarketData()).get_return_series(days=7)
    by_key = {row["key"]: row for row in result["series"]}

    assert by_key["kospi"]["points"][-1]["return_rate"] == 5
    assert by_key["actual_portfolio"]["points"][-1]["return_rate"] == 10
    assert by_key["alphapilot"]["points"][-1]["return_rate"] == 20


def test_missing_quote_is_not_valued_at_purchase_price():
    repo = InMemoryRepository()
    repo.create_asset(dict(market="KR", ticker="005930", name="Stock", quantity=2, avg_price=100))
    repo.create_asset(dict(market="CASH", ticker="KRW", name="Cash", quantity=1000, avg_price=1))
    summary = PortfolioService(repo).get_summary()
    assert summary.total_market_value is None
    assert summary.total_profit_loss is None
    assert summary.total_return_rate is None
    assert summary.valuation_status == "partial"
    assert summary.valued_market_value == 1000
    assert summary.valued_asset_count == 1
    assert summary.asset_returns[0]["current_price"] is None
    assert summary.asset_returns[0]["valuation_status"] == "missing"
    assert summary.value_history == []
    assert summary.rebalance_suggestions == []
    result = PortfolioService(repo).create_snapshot()
    assert result["snapshot"] is None
    assert repo.list_portfolio_snapshots() == []


def test_stale_quote_preserves_origin_without_claiming_current_valuation():
    class StaleMarket(FakeMarketData):
        def fetch_price_history(self, market, ticker):
            result = super().fetch_price_history(market, ticker)
            result.is_stale = True
            result.provider = "pykrx"
            result.last_trading_date = "2026-05-21"
            return result

    repo = InMemoryRepository()
    repo.create_asset(dict(market="KR", ticker="005930", name="Stock", quantity=2, avg_price=100))
    summary = PortfolioService(repo, StaleMarket()).get_summary()
    assert summary.total_market_value is None
    assert summary.valuation_status == "unavailable"
    row = summary.asset_returns[0]
    assert row["valuation_status"] == "stale"
    assert row["provider"] == "pykrx"
    assert row["last_trading_date"] == "2026-05-21"
    assert row["last_observed_price_native"] == 120
    assert row["net_return_rate"] is None


def test_report_summary_preserves_unavailable_valuation():
    from app.services.report.pipeline import ReportService

    service = ReportService.__new__(ReportService)
    result = service._report_portfolio_summary(
        {"valuation_status": "partial", "total_market_value": None, "total_return_rate": None}
    )
    assert result.total_market_value is None
    assert result.total_return_rate is None
    assert "data-limited" in result.allocation_comment


def test_invalid_quote_is_json_safe_and_cannot_create_a_valuation():
    class InvalidMarket(FakeMarketData):
        def fetch_price_history(self, market, ticker):
            result = super().fetch_price_history(market, ticker)
            result.current_price = float("nan")
            return result

    repo = InMemoryRepository()
    repo.create_asset(dict(market="KR", ticker="005930", name="Stock", quantity=1, avg_price=100))
    summary = PortfolioService(repo, InvalidMarket()).get_summary()
    assert summary.asset_returns[0]["last_observed_price_native"] is None
    assert summary.domestic_value is None


def test_single_close_does_not_claim_zero_daily_change():
    class SingleCloseMarket(FakeMarketData):
        def fetch_price_history(self, market, ticker):
            result = super().fetch_price_history(market, ticker)
            result.dataframe = result.dataframe.tail(1)
            return result

    repo = InMemoryRepository()
    repo.create_asset(dict(market="KR", ticker="005930", name="Stock", quantity=1, avg_price=100))
    summary = PortfolioService(repo, SingleCloseMarket()).get_summary()
    assert summary.total_market_value == 120
    assert summary.daily_profit_loss is None
    assert summary.daily_return_rate is None
    assert summary.asset_returns[0]["daily_profit_loss"] is None


def test_missing_price_history_does_not_draw_purchase_cost_as_market_value():
    class NoHistoryMarket(FakeMarketData):
        def fetch_price_history(self, market, ticker):
            result = super().fetch_price_history(market, ticker)
            result.dataframe = pd.DataFrame()
            return result

    repo = InMemoryRepository()
    repo.create_asset(dict(market="KR", ticker="005930", name="Stock", quantity=1, avg_price=100))
    summary = PortfolioService(repo, NoHistoryMarket()).get_summary()
    assert summary.total_market_value == 120
    assert summary.value_history == []


def test_report_prompt_explicitly_preserves_unavailable_portfolio_values():
    from app.services.report.prompt_builder import build_prompt

    prompt = build_prompt("global")
    assert "Preserve null portfolio values" in prompt
    assert "never replace them with zero or purchase cost" in prompt


def test_krw_krx_etf_is_not_converted_with_usd_rate():
    service = PortfolioService(InMemoryRepository(), FakeMarketData())

    kr_etf = {"market": "ETF", "ticker": "069500", "currency": "KRW"}
    legacy_us_etf = {"market": "ETF", "ticker": "SPY", "currency": "KRW"}
    us_etf = {"market": "ETF", "ticker": "SPY", "currency": "USD"}

    assert service._fx_rate(kr_etf, "KRW", 1400) == 1.0
    assert service._fx_rate(legacy_us_etf, "KRW", 1400) == 1400
    assert service._fx_rate(us_etf, "USD", 1400) == 1400
    assert service._fx_rate({"market": "KR", "ticker": "005930"}, "KRW", 1400) == 1.0


def test_summary_can_finish_fx_persistence_during_price_preload():
    price_work_started, saved = Event(), Event()

    class Repo(InMemoryRepository):
        def update_settings(self, settings_id, data):
            result = super().update_settings(settings_id, data)
            saved.set()
            return result

    class Market(FakeMarketData):
        def fetch_usd_krw_rate(self, fallback=None):
            assert price_work_started.wait(2)
            return 1311

        def preload_portfolio_prices(self, assets, *, daily_only, after_price_read):
            price_work_started.set()
            after_price_read()
            assert saved.wait(2)

    repo = Repo()
    repo.upsert_settings({"usd_krw_rate": 1400})
    summary = PortfolioService(repo, Market()).get_summary()
    assert saved.is_set()
    assert summary.usd_krw_rate == repo.get_settings()["usd_krw_rate"] == 1311


def test_failed_fx_write_overlaps_valuation_and_revalues_with_stored_rate(monkeypatch):
    valuation_started, saving = Event(), Event()
    saw_valuation = []

    class Repo(InMemoryRepository):
        def update_settings(self, settings_id, data):
            saving.set()
            saw_valuation.append(valuation_started.wait(1))
            raise RuntimeError("write failed")

    class Market(FakeMarketData):
        def fetch_usd_krw_rate(self, fallback=None):
            return 1300

    repo = Repo()
    repo.upsert_settings({"usd_krw_rate": 1400})
    repo.create_asset(dict(market="US", ticker="AAPL", name="Apple", quantity=1, avg_price=75))
    original = PortfolioService._apply_cost_adjusted_returns
    attempted = []

    def observe(service, rows, settings):
        assert saving.wait(1)
        attempted.append(rows[0]["fx_rate"])
        valuation_started.set()
        return original(service, rows, settings)

    monkeypatch.setattr(PortfolioService, "_apply_cost_adjusted_returns", observe)
    summary = PortfolioService(repo, Market()).get_summary()
    assert saw_valuation == [True]
    assert attempted == [1300, 1400]
    assert summary.usd_krw_rate == repo.get_settings()["usd_krw_rate"] == 1400
    assert summary.total_market_value == 80 * 1400
