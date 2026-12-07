from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from math import isfinite
from time import perf_counter
from typing import Any

from app.config import (
    get_env_application_defaults,
    persist_usd_krw_rate,
    resolve_application_settings,
)
from app.db.supabase_client import Repository
from app.models.portfolio import PortfolioSummaryResponse
from app.models.settings import Settings
from app.services.market_data_service import PORTFOLIO_HISTORY_BARS
from app.utils.assets import held_assets
from app.utils.logging import log_external_failure, log_structured_event
from app.utils.tickers import is_kr_listed_etf

# 집중도 경고 임계치 (Phase 4-3). 단일 종목 임계치는 설정 target_max_asset_pct를 따른다.
SINGLE_SECTOR_WEIGHT_WARNING = 40.0
UNCLASSIFIED_SECTOR = "미분류"

MARKET_LABELS = {"KR": "국내", "US": "미국", "ETF": "미국 ETF", "CASH": "현금"}
ALLOCATION_BUCKET_LABELS = {"domestic": "국내", "global": "글로벌", "cash": "현금"}


class PortfolioService:
    def __init__(self, repository: Repository, market_data_service: Any | None = None) -> None:
        self.repository = repository
        self.market_data_service = market_data_service

    def get_summary(self) -> PortfolioSummaryResponse:
        stages: dict[str, float] = {}
        checkpoint = perf_counter()

        def mark(stage: str) -> None:
            nonlocal checkpoint
            now = perf_counter()
            stages[stage] = round((now - checkpoint) * 1000, 1)
            checkpoint = now

        fetch_fx = getattr(self.market_data_service, "fetch_usd_krw_rate", None)
        fx_interval: tuple[float, float] | None = None

        def timed_fx() -> float | None:
            nonlocal fx_interval
            started = perf_counter()
            try:
                quote = fetch_fx(None)
                if quote is not None and isfinite(float(quote)) and float(quote) > 0:
                    return round(float(quote), 4)
                return None
            except Exception as exc:
                log_external_failure("market_data", exc, {"operation": "portfolio_usd_krw_rate"})
                return None
            finally:
                fx_interval = (started, perf_counter())

        # Give the cold price read priority on the shared Supabase connection.
        # The FX worker can then persist while the request thread decodes and values prices.
        with ThreadPoolExecutor(max_workers=1) as executor:
            fx_quote = executor.submit(timed_fx) if fetch_fx is not None else None
            cache_date = getattr(self.market_data_service, "cold_portfolio_cache_date", None)
            if cache_date is None:
                overview, daily_rows = self.repository.get_portfolio_overview_history(), None
            else:
                overview, daily_rows = self.repository.get_cold_portfolio_overview(cache_date)
            settings_row, asset_rows, latest_summary, snapshots = overview
            app_settings = resolve_application_settings(
                settings_row, get_env_application_defaults()
            )

            fallback = round(float(app_settings.usd_krw_rate), 4)
            rate_job: Future[float] | None = None
            save_interval: tuple[float, float] | None = None

            def save_rate(quote: Future[float | None]) -> float:
                nonlocal save_interval
                latest = quote.result()
                if latest is None or abs(latest - fallback) < 0.0001:
                    return fallback if latest is None else latest
                started = perf_counter()
                try:
                    persist_usd_krw_rate(
                        self.repository,
                        app_settings,
                        latest,
                        settings_id=(settings_row or {}).get("id"),
                    )
                    return latest
                except Exception as exc:
                    log_external_failure(
                        "market_data", exc, {"operation": "portfolio_usd_krw_rate"}
                    )
                    return fallback
                finally:
                    save_interval = (started, perf_counter())

            def start_save() -> None:
                nonlocal rate_job
                if fx_quote is not None and rate_job is None:
                    rate_job = executor.submit(save_rate, fx_quote)

            assets = held_assets(asset_rows)
            mark("overview_inputs_ms")
            value_history = self._snapshot_value_history(snapshots)
            daily_only = len(value_history) >= 2
            mark("snapshots_ms")
            price_started = checkpoint
            preload = getattr(self.market_data_service, "preload_portfolio_prices", None)
            if preload is not None:
                options = {"prefetched_daily_rows": daily_rows} if daily_rows is not None else {}
                preload(assets, daily_only=daily_only, after_price_read=start_save, **options)
            start_save()
            mark("price_preload_ms")
            price_finished = checkpoint
            quotes = []
            for asset in assets:
                result = self._price_result(asset, daily_only=daily_only)
                quotes.append((asset, result, self._current_price(asset, result)))
            mark("held_quotes_ms")
            join_started = perf_counter()
            proposed = fx_quote.result() if fx_quote is not None else None
            rate = fallback if proposed is None else proposed
            if rate_job is not None and rate_job.done():
                rate = rate_job.result()
            valuation_started = perf_counter()
            summary = self._value_summary(quotes, value_history, latest_summary, app_settings, rate)
            valuation_finished = perf_counter()
            confirmed = rate_job.result() if rate_job is not None else fallback
            join_finished = perf_counter()
            if confirmed != rate:
                # The write failed while computing. Reuse the same quotes and snapshots.
                summary = self._value_summary(
                    quotes, value_history, latest_summary, app_settings, confirmed
                )
            valuation_ms = (
                (valuation_finished - valuation_started) + (perf_counter() - join_finished)
            ) * 1000
        stages["fx_resolution_ms"] = round(
            ((valuation_started - join_started) + (join_finished - valuation_finished)) * 1000, 1
        )
        stages["valuation_ms"] = round(valuation_ms, 1)
        log_structured_event("portfolio", "summary_stages", stages)
        if fx_interval is not None:
            fx_started, fx_finished = fx_interval
            apply_started, apply_finished = save_interval or (fx_finished, fx_finished)
            log_structured_event(
                "portfolio",
                "fx_resolution",
                {
                    "wait_ms": round(max(0.0, fx_finished - join_started) * 1000, 1),
                    "apply_ms": round((apply_finished - apply_started) * 1000, 1),
                    "valuation_overlap_ms": round(
                        max(
                            0.0,
                            min(apply_finished, valuation_finished)
                            - max(apply_started, valuation_started),
                        )
                        * 1000,
                        1,
                    ),
                    "apply_wait_ms": round(
                        max(0.0, apply_finished - max(valuation_finished, apply_started)) * 1000, 1
                    ),
                },
            )
            overlap = max(0.0, min(price_finished, fx_finished) - max(price_started, fx_started))
            log_structured_event(
                "portfolio",
                "price_fx_overlap",
                {
                    "fx_ms": round((fx_finished - fx_started) * 1000, 1),
                    "price_ms": stages["price_preload_ms"],
                    "overlap_ms": round(overlap * 1000, 1),
                    "price_after_fx_ms": round(
                        max(0.0, price_finished - max(fx_finished, price_started)) * 1000, 1
                    ),
                },
            )
        return summary

    def _value_summary(
        self,
        quotes: list[tuple[dict[str, Any], Any | None, float | None]],
        value_history: list[dict[str, Any]],
        latest_summary: str | None,
        app_settings: Settings,
        usd_krw_rate: float,
    ) -> PortfolioSummaryResponse:
        valued_count = sum(price is not None for _, _, price in quotes)
        complete = valued_count == len(quotes)
        rows = []
        history_inputs = []
        totals = {
            "total_market_value": 0.0,
            "total_cost": 0.0,
            "daily_profit_loss": 0.0,
            "previous_market_value": 0.0,
            "domestic_value": 0.0,
            "global_value": 0.0,
            "cash_value": 0.0,
        }

        for asset, price_result, current_price_native in quotes:
            quantity = float(asset.get("quantity") or 0)
            avg_price = float(asset.get("avg_price") or 0)
            currency = self._asset_currency(asset)
            fx_rate = self._fx_rate(asset, currency, usd_krw_rate)
            cost_native = quantity * avg_price
            available = current_price_native is not None
            value_native = quantity * current_price_native if available else 0.0
            cost = cost_native * fx_rate
            current_price = current_price_native * fx_rate if available else 0.0
            value = value_native * fx_rate
            profit_loss = value - cost
            return_rate = (profit_loss / cost * 100) if cost else 0.0
            daily_change = self._daily_change(asset, quantity, fx_rate, price_result)
            daily_profit_loss = daily_change["profit_loss"]
            previous_value = value - daily_profit_loss
            market = asset.get("market")

            if market == "KR":
                totals["domestic_value"] += value
            elif market == "CASH":
                totals["cash_value"] += value
            else:
                totals["global_value"] += value

            totals["total_market_value"] += value
            totals["total_cost"] += cost
            totals["daily_profit_loss"] += daily_profit_loss
            totals["previous_market_value"] += previous_value
            rows.append(
                {
                    "ticker": asset.get("ticker"),
                    "name": asset.get("name"),
                    "market": market,
                    "sector": asset.get("sector"),
                    "currency": currency,
                    "fx_rate": round(fx_rate, 4),
                    "base_currency": "KRW",
                    "avg_price_native": round(avg_price, 4),
                    "valuation_status": (
                        "current"
                        if available
                        else "stale" if getattr(price_result, "is_stale", False) else "missing"
                    ),
                    "provider": (
                        "cash" if market == "CASH" else getattr(price_result, "provider", None)
                    ),
                    "last_trading_date": str(getattr(price_result, "last_trading_date", "") or "")
                    or None,
                    "data_quality_note": getattr(price_result, "data_quality_note", None),
                    "last_observed_price_native": self._observed_price(price_result),
                    "current_price_native": round(current_price_native, 4) if available else None,
                    "current_price": round(current_price, 2),
                    "market_value_native": round(value_native, 2),
                    "cost_native": round(cost_native, 2),
                    "market_value": round(value, 2),
                    "cost": round(cost, 2),
                    "profit_loss": round(profit_loss, 2),
                    "return_rate": round(return_rate, 2),
                    "daily_profit_loss": round(daily_profit_loss, 2),
                    "daily_return_rate": daily_change["return_rate"],
                    "previous_close_native": daily_change["previous_close_native"],
                }
            )
            history_inputs.append((asset, quantity, fx_rate, value, price_result))

        for row in rows:
            if row["valuation_status"] != "current":
                for key in (
                    "current_price",
                    "market_value_native",
                    "market_value",
                    "profit_loss",
                    "return_rate",
                    "daily_profit_loss",
                    "daily_return_rate",
                ):
                    row[key] = None
            if row["market"] != "CASH" and row["previous_close_native"] is None:
                row["daily_profit_loss"] = None
                row["daily_return_rate"] = None
        daily_complete = complete and all(row["daily_profit_loss"] is not None for row in rows)
        net_totals = self._apply_cost_adjusted_returns(rows, app_settings)

        total_value = totals["total_market_value"]
        total_cost = totals["total_cost"]
        total_profit_loss = total_value - total_cost
        total_return_rate = (total_profit_loss / total_cost * 100) if total_cost else 0.0
        daily_profit_loss = totals["daily_profit_loss"]
        previous_value = totals["previous_market_value"]
        daily_return_rate = (daily_profit_loss / previous_value * 100) if previous_value else 0.0

        allocation = []
        for row in rows:
            weight = (row["market_value"] / total_value * 100) if total_value and complete else 0.0
            allocation.append({**row, "weight": round(weight, 2) if complete else None})

        exposures = self._exposures(allocation, app_settings.target_max_asset_pct)
        drift = self._allocation_drift(totals, total_value, app_settings)

        if complete and len(value_history) < 2:
            sources = [self._value_history_source(*inputs) for inputs in history_inputs]
            value_history = self._portfolio_value_history(sources)

        summary = PortfolioSummaryResponse(
            valuation_status=(
                "complete" if complete else "partial" if valued_count else "unavailable"
            ),
            valued_market_value=round(total_value, 2),
            valued_asset_count=valued_count,
            total_asset_count=len(rows),
            total_market_value=round(total_value, 2) if complete else None,
            total_cost=round(total_cost, 2),
            total_profit_loss=round(total_profit_loss, 2) if complete else None,
            total_return_rate=round(total_return_rate, 2) if complete else None,
            daily_profit_loss=round(daily_profit_loss, 2) if daily_complete else None,
            daily_return_rate=round(daily_return_rate, 2) if daily_complete else None,
            domestic_value=(
                round(totals["domestic_value"], 2)
                if all(row["market_value"] is not None for row in rows if row["market"] == "KR")
                else None
            ),
            global_value=(
                round(totals["global_value"], 2)
                if all(
                    row["market_value"] is not None
                    for row in rows
                    if row["market"] not in {"KR", "CASH"}
                )
                else None
            ),
            cash_value=round(totals["cash_value"], 2),
            base_currency="KRW",
            usd_krw_rate=round(usd_krw_rate, 4),
            daily_asset_changes=sorted(
                [
                    {
                        "ticker": row["ticker"],
                        "name": row["name"],
                        "market": row["market"],
                        "daily_profit_loss": row["daily_profit_loss"],
                        "daily_return_rate": row["daily_return_rate"],
                    }
                    for row in rows
                    if row["daily_profit_loss"] not in (None, 0)
                ],
                key=lambda row: abs(row["daily_profit_loss"]),
                reverse=True,
            ),
            value_history=value_history if complete else [],
            asset_allocation=allocation,
            asset_returns=rows,
            latest_report_summary=latest_summary,
            currency_exposure=exposures["currency"] if complete else [],
            market_exposure=exposures["market"] if complete else [],
            sector_exposure=exposures["sector"] if complete else [],
            concentration_warnings=exposures["warnings"] if complete else [],
            allocation_drift=drift["rows"] if complete else [],
            rebalance_suggestions=drift["suggestions"] if complete else [],
            total_net_profit_loss=round(net_totals["net_profit_loss"], 2) if complete else None,
            total_net_return_rate=round(net_totals["net_return_rate"], 2) if complete else None,
        )
        return summary

    def _apply_cost_adjusted_returns(
        self,
        rows: list[dict[str, Any]],
        app_settings: Any,
    ) -> dict[str, float]:
        """수수료/거래세/환전 스프레드를 차감한 추정 수익률을 행마다 채운다 (Phase 5-4).

        매수측 비용은 매입금액, 매도측 비용은 현재 평가금액 기준의 추정치다.
        """
        fee = float(app_settings.fee_rate_pct) / 100
        kr_tax = float(app_settings.kr_tax_rate_pct) / 100
        fx_spread = float(app_settings.fx_spread_pct) / 100
        total_net_profit = 0.0
        total_cost = 0.0
        for row in rows:
            if row.get("market_value") is None:
                row.update(estimated_costs=None, net_profit_loss=None, net_return_rate=None)
                continue
            cost = float(row.get("cost") or 0)
            value = float(row.get("market_value") or 0)
            total_cost += cost
            if row.get("market") == "CASH":
                row["estimated_costs"] = 0.0
                row["net_profit_loss"] = row.get("profit_loss", 0.0)
                row["net_return_rate"] = row.get("return_rate", 0.0)
                total_net_profit += float(row.get("profit_loss") or 0)
                continue
            is_usd = str(row.get("currency") or "") == "USD"
            buy_side = cost * (fee + (fx_spread if is_usd else 0))
            sell_side = value * (
                fee + (kr_tax if row.get("market") == "KR" else 0) + (fx_spread if is_usd else 0)
            )
            estimated_costs = buy_side + sell_side
            net_profit = float(row.get("profit_loss") or 0) - estimated_costs
            row["estimated_costs"] = round(estimated_costs, 2)
            row["net_profit_loss"] = round(net_profit, 2)
            row["net_return_rate"] = round((net_profit / cost * 100) if cost else 0.0, 2)
            total_net_profit += net_profit
        return {
            "net_profit_loss": total_net_profit,
            "net_return_rate": (total_net_profit / total_cost * 100) if total_cost else 0.0,
        }

    def _allocation_drift(
        self,
        totals: dict[str, float],
        total_value: float,
        app_settings: Any,
    ) -> dict[str, Any]:
        """목표 배분 대비 드리프트와 리밸런스 제안 문구를 계산한다 (Phase 5-2)."""
        targets = {
            "domestic": float(app_settings.target_domestic_pct),
            "global": float(app_settings.target_global_pct),
            "cash": float(app_settings.target_cash_pct),
        }
        actuals = {
            "domestic": (totals["domestic_value"] / total_value * 100) if total_value else 0.0,
            "global": (totals["global_value"] / total_value * 100) if total_value else 0.0,
            "cash": (totals["cash_value"] / total_value * 100) if total_value else 0.0,
        }
        band = float(app_settings.rebalance_band_pct)
        drift_rows = []
        suggestions = []
        for key, label in ALLOCATION_BUCKET_LABELS.items():
            drift_value = actuals[key] - targets[key]
            exceeded = total_value > 0 and abs(drift_value) > band
            drift_rows.append(
                {
                    "key": key,
                    "label": label,
                    "target_pct": round(targets[key], 2),
                    "actual_pct": round(actuals[key], 2),
                    "drift_pct": round(drift_value, 2),
                    "exceeded": exceeded,
                }
            )
            if not exceeded:
                continue
            gap = f"목표({targets[key]:.0f}%)보다 {abs(drift_value):.1f}%p"
            if drift_value > 0:
                advice = (
                    "추천 후보 중심의 분할 매수를 검토하세요."
                    if key == "cash"
                    else "비중 축소를 검토하세요."
                )
                suggestions.append(f"{label} 비중이 {gap} 높습니다. {advice}")
            else:
                advice = (
                    "현금 확보를 검토하세요."
                    if key == "cash"
                    else "분할 매수로 비중 확대를 검토하세요."
                )
                suggestions.append(f"{label} 비중이 {gap} 낮습니다. {advice}")
        return {"rows": drift_rows, "suggestions": suggestions}

    def _exposures(
        self,
        allocation: list[dict[str, Any]],
        max_asset_pct: float,
    ) -> dict[str, Any]:
        """통화/시장/섹터 노출 비중과 집중도 경고를 계산한다 (Phase 4-3)."""

        def grouped(key_fn: Any, label_fn: Any = None) -> list[dict[str, Any]]:
            buckets: dict[str, dict[str, float]] = {}
            for row in allocation:
                key = key_fn(row)
                bucket = buckets.setdefault(key, {"value": 0.0, "weight": 0.0})
                bucket["value"] += float(row.get("market_value") or 0)
                bucket["weight"] += float(row.get("weight") or 0)
            return sorted(
                [
                    {
                        "key": key,
                        "label": label_fn(key) if label_fn else key,
                        "value": round(bucket["value"], 2),
                        "weight": round(bucket["weight"], 2),
                    }
                    for key, bucket in buckets.items()
                ],
                key=lambda item: item["value"],
                reverse=True,
            )

        currency_exposure = grouped(lambda row: str(row.get("currency") or "KRW"))
        market_exposure = grouped(
            lambda row: str(row.get("market") or "기타"),
            lambda key: MARKET_LABELS.get(key, key),
        )
        sector_exposure = grouped(
            lambda row: (
                "현금"
                if row.get("market") == "CASH"
                else str(row.get("sector") or UNCLASSIFIED_SECTOR)
            )
        )

        warnings = []
        for row in allocation:
            weight = float(row.get("weight") or 0)
            if row.get("market") != "CASH" and weight > max_asset_pct:
                warnings.append(
                    f"단일 종목 {row.get('ticker')} 비중이 {weight:.1f}%로 "
                    f"{max_asset_pct:.0f}%를 초과합니다. 분산을 검토하세요."
                )
        for item in sector_exposure:
            if item["key"] in {"현금", UNCLASSIFIED_SECTOR}:
                continue
            if item["weight"] > SINGLE_SECTOR_WEIGHT_WARNING:
                warnings.append(
                    f"{item['label']} 섹터 비중이 {item['weight']:.1f}%로 "
                    f"{SINGLE_SECTOR_WEIGHT_WARNING:.0f}%를 초과합니다. 섹터 분산을 검토하세요."
                )
        return {
            "currency": currency_exposure,
            "market": market_exposure,
            "sector": sector_exposure,
            "warnings": warnings,
        }

    def create_snapshot(self) -> dict[str, Any]:
        summary = self.get_summary()
        if (
            summary.valuation_status != "complete"
            or summary.daily_profit_loss is None
            or summary.daily_return_rate is None
        ):
            return {
                "snapshot": None,
                "status": "data-limited",
                "summary": summary.model_dump(mode="json"),
            }
        snapshot = self.repository.create_portfolio_snapshot(
            {
                "report_id": None,
                "report_type": "manual",
                "snapshot_date": datetime.now(timezone.utc).date().isoformat(),
                "total_market_value": summary.total_market_value,
                "total_cost": summary.total_cost,
                "total_profit_loss": summary.total_profit_loss,
                "total_return_rate": summary.total_return_rate,
                "daily_profit_loss": summary.daily_profit_loss,
                "daily_return_rate": summary.daily_return_rate,
                "domestic_value": summary.domestic_value,
                "global_value": summary.global_value,
                "cash_value": summary.cash_value,
                "usd_krw_rate": summary.usd_krw_rate,
                "asset_allocation": summary.asset_allocation,
                "asset_returns": summary.asset_returns,
            }
        )
        return {"snapshot": snapshot, "summary": summary.model_dump(mode="json")}

    def _price_result(self, asset: dict[str, Any], *, daily_only: bool = False) -> Any | None:
        if asset.get("market") == "CASH" or self.market_data_service is None:
            return None
        try:
            fetch = getattr(self.market_data_service, "fetch_portfolio_price", None)
            if fetch is not None:
                return fetch(asset["market"], asset["ticker"], daily_only=daily_only)
            return self.market_data_service.fetch_price_history(asset["market"], asset["ticker"])
        except Exception as exc:
            log_external_failure(
                "market_data",
                exc,
                {"operation": "portfolio_price_result", "ticker": asset.get("ticker")},
            )
            return None

    @staticmethod
    def _observed_price(price_result: Any | None) -> float | None:
        try:
            price = float(price_result.current_price)
            return price if isfinite(price) and price > 0 else None
        except (AttributeError, TypeError, ValueError):
            return None

    def _current_price(self, asset: dict[str, Any], price_result: Any | None) -> float | None:
        if asset.get("market") == "CASH":
            return float(asset.get("avg_price") or 0)
        try:
            if (
                price_result
                and price_result.current_price is not None
                and not price_result.is_stale
            ):
                price = float(price_result.current_price)
                return price if isfinite(price) and price > 0 else None
        except Exception as exc:
            log_external_failure(
                "market_data",
                exc,
                {"operation": "portfolio_current_price", "ticker": asset.get("ticker")},
            )
        return None

    def _daily_change(
        self,
        asset: dict[str, Any],
        quantity: float,
        fx_rate: float,
        price_result: Any | None,
    ) -> dict[str, Any]:
        if asset.get("market") == "CASH" or self.market_data_service is None:
            return {
                "profit_loss": 0.0,
                "return_rate": 0.0,
                "previous_close_native": None,
            }
        try:
            frame = price_result.dataframe if price_result else None
            if (
                price_result is None
                or price_result.is_stale
                or frame is None
                or frame.empty
                or "close" not in frame
                or len(frame) < 2
            ):
                return {
                    "profit_loss": 0.0,
                    "return_rate": 0.0,
                    "previous_close_native": None,
                }
            current_close = float(frame.iloc[-1]["close"])
            previous_close = float(frame.iloc[-2]["close"])
            profit_loss = (current_close - previous_close) * quantity * fx_rate
            previous_value = previous_close * quantity * fx_rate
            return_rate = (profit_loss / previous_value * 100) if previous_value else 0.0
            return {
                "profit_loss": round(profit_loss, 2),
                "return_rate": round(return_rate, 2),
                "previous_close_native": round(previous_close, 4),
            }
        except Exception as exc:
            log_external_failure(
                "market_data",
                exc,
                {"operation": "portfolio_daily_change", "ticker": asset.get("ticker")},
            )
            return {
                "profit_loss": 0.0,
                "return_rate": 0.0,
                "previous_close_native": None,
            }

    def _value_history_source(
        self,
        asset: dict[str, Any],
        quantity: float,
        fx_rate: float,
        current_value: float,
        price_result: Any | None,
    ) -> dict[str, Any]:
        if asset.get("market") == "CASH":
            return {"kind": "cash", "current_value": current_value}
        if (
            price_result is None
            or price_result.dataframe.empty
            or "close" not in price_result.dataframe
        ):
            return {"kind": "unavailable", "current_value": None}
        frame = price_result.dataframe.tail(PORTFOLIO_HISTORY_BARS)
        values = {
            index.date().isoformat(): round(float(row["close"]) * quantity * fx_rate, 2)
            for index, row in frame.iterrows()
        }
        return {"kind": "market", "values": values, "current_value": current_value}

    def _portfolio_value_history(self, sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if any(source.get("kind") == "unavailable" for source in sources):
            return []
        market_dates = sorted(
            {
                date
                for source in sources
                if source.get("kind") == "market"
                for date in source.get("values", {})
            }
        )[-30:]
        if not market_dates:
            total_value = sum(float(source.get("current_value") or 0) for source in sources)
            return [
                {
                    "date": "",
                    "total_market_value": round(total_value, 2),
                    "daily_profit_loss": 0.0,
                    "daily_return_rate": 0.0,
                }
            ]

        history = []
        previous_total = None
        for date in market_dates:
            total = 0.0
            for source in sources:
                if source.get("kind") == "cash":
                    total += float(source.get("current_value") or 0)
                    continue
                values = source.get("values", {})
                available_dates = [candidate for candidate in values if candidate <= date]
                if available_dates:
                    total += float(values[max(available_dates)])
            daily_profit_loss = 0.0 if previous_total is None else total - previous_total
            daily_return_rate = (
                (daily_profit_loss / previous_total * 100) if previous_total else 0.0
            )
            history.append(
                {
                    "date": date,
                    "total_market_value": round(total, 2),
                    "daily_profit_loss": round(daily_profit_loss, 2),
                    "daily_return_rate": round(daily_return_rate, 2),
                }
            )
            previous_total = total
        return history

    def _snapshot_value_history(
        self, snapshots: list[dict[str, Any]] | None = None
    ) -> list[dict[str, Any]]:
        if snapshots is None:
            try:
                snapshots = self.repository.list_portfolio_snapshots(limit=90, history_only=True)
            except Exception as exc:
                log_external_failure(
                    "portfolio_snapshots",
                    exc,
                    {"operation": "list_portfolio_snapshots"},
                )
                return []
        rows = sorted(
            snapshots,
            key=lambda row: (
                row.get("snapshot_date") or self._date_from_iso(row.get("created_at")),
                row.get("created_at") or "",
            ),
        )[-60:]
        history = []
        previous_total = None
        for row in rows:
            total = float(row.get("total_market_value") or 0)
            daily_profit_loss = 0.0 if previous_total is None else total - previous_total
            daily_return_rate = (
                (daily_profit_loss / previous_total * 100) if previous_total else 0.0
            )
            history.append(
                {
                    "date": row.get("snapshot_date") or self._date_from_iso(row.get("created_at")),
                    "created_at": row.get("created_at"),
                    "report_type": row.get("report_type"),
                    "source": "snapshot",
                    "total_market_value": round(total, 2),
                    "daily_profit_loss": round(daily_profit_loss, 2),
                    "daily_return_rate": round(daily_return_rate, 2),
                }
            )
            previous_total = total
        return history

    def _date_from_iso(self, value: Any) -> str:
        text = str(value or "")
        return text[:10] if len(text) >= 10 else ""

    def _asset_currency(self, asset: dict[str, Any]) -> str:
        currency = str(asset.get("currency") or "").strip().upper()
        if currency:
            return currency
        if str(asset.get("market") or "").upper() in {"US", "ETF"}:
            return "USD"
        return "KRW"

    def _fx_rate(self, asset: dict[str, Any], currency: str, usd_krw_rate: float) -> float:
        market = str(asset.get("market") or "").upper()
        if currency == "USD" or market == "US":
            return usd_krw_rate
        if market == "ETF":
            # A KRW ETF with a KRX listing code is quoted in KRW. Other ETF rows keep the legacy
            # USD treatment because the API defaults currency to KRW for manually entered ETFs.
            if currency == "KRW" and is_kr_listed_etf(market, str(asset.get("ticker") or "")):
                return 1.0
            return usd_krw_rate
        return 1.0
