"""Native reports; chart observations never alter a native account or position."""

from pathlib import Path

import pandas as pd
from nautilus_trader.common.actor import Actor
from nautilus_trader.config import ActorConfig
from nautilus_trader.core import nautilus_pyo3 as pyo3
from nautilus_trader.model.data import BarType
from nautilus_trader.model.enums import AccountType

from .storage import clean


def overview(result):
    keys = (
        "id",
        "status",
        "engine",
        "config",
        "duration_seconds",
        "chart_statistics",
        "strategies",
        "period",
        "nautilus_version",
        "created_at",
        "metrics",
        "data_quality",
        "error",
        "tearsheet",
    )
    value = {key: result[key] for key in keys if key in result}
    curve = result.get("equity_curve", [])
    value["equity_curve"] = [curve[0], curve[-1]] if curve else []
    return value


class ObservationConfig(ActorConfig, frozen=True):
    bar_types: list[str]
    venue: str
    currency: str
    external_bars_open_stamped: bool = False


class Observations(Actor):
    def __init__(self, config):
        super().__init__(config)
        self.bars = []
        self.equity = []
        self.prices = {}

    def on_start(self):
        self.msgbus.subscribe("events.account.*", handler=self.on_account)
        for kind in self.config.bar_types:
            self.subscribe_bars(BarType.from_str(kind))

    def on_stop(self):
        self.msgbus.unsubscribe("events.account.*", handler=self.on_account)

    def on_bar(self, bar):
        stamp = bar.ts_event
        if self.config.external_bars_open_stamped:
            stamp += int(bar.bar_type.spec.timedelta.value)
        self.prices[bar.bar_type.instrument_id] = bar.close.as_double()
        self.bars.append(
            {
                "timestamp": pd.Timestamp(stamp, unit="ns", tz="UTC").isoformat(),
                "instrument_id": str(bar.bar_type.instrument_id),
                "open": bar.open.as_double(),
                "high": bar.high.as_double(),
                "low": bar.low.as_double(),
                "close": bar.close.as_double(),
                "volume": bar.volume.as_double(),
            }
        )
        self.sample(stamp)

    def on_account(self, event):
        if self.prices:
            self.sample(event.ts_event)

    def sample(self, stamp):
        from nautilus_trader.model.identifiers import Venue
        from nautilus_trader.model.objects import Currency

        account = self.cache.account_for_venue(Venue(self.config.venue))
        if account is None:
            return
        quote = Currency.from_str(self.config.currency)
        balance = account.balance_total(quote)
        if balance is None:
            return
        equity = balance.as_double()
        if account.type == AccountType.CASH:
            for currency, total in account.balances_total().items():
                if currency == quote or total.as_double() == 0:
                    continue
                candidates = [
                    i
                    for i in self.cache.instruments()
                    if getattr(i, "base_currency", None) == currency
                    and i.quote_currency == quote
                    and i.id in self.prices
                ]
                if not candidates:
                    return  # no invented FX conversion
                equity += total.as_double() * self.prices[candidates[0].id]
        else:
            values = self.portfolio.unrealized_pnls(Venue(self.config.venue))
            if any(c != quote and v.as_double() != 0 for c, v in values.items()):
                return
            equity += values.get(quote).as_double() if quote in values else 0
        point = {
            "timestamp": pd.Timestamp(stamp, unit="ns", tz="UTC").isoformat(),
            "equity": equity,
            "cash_total": balance.as_double(),
            "cash_available": account.balance_free(quote).as_double(),
            "position_value": equity - balance.as_double(),
        }
        if self.equity and self.equity[-1]["timestamp"] == point["timestamp"]:
            self.equity[-1] = point
        else:
            self.equity.append(point)


def native_reports(engine):
    frames = {
        "orders": engine.trader.generate_orders_report(),
        "fills": engine.trader.generate_fills_report(),
        "order_fills": engine.trader.generate_order_fills_report(),
        "positions": engine.trader.generate_positions_report(),
    }
    for account in engine.cache.accounts():
        from nautilus_trader.model.identifiers import Venue

        venue = Venue(account.id.get_issuer())
        frames[f"account_{venue}"] = engine.trader.generate_account_report(venue)
    for key, frame in frames.items():
        order = next(
            (
                name
                for name in ("ts_event", "ts_init", "ts_opened")
                if name in frame.columns
            ),
            None,
        )
        if order:
            frames[key] = frame.sort_values(order, kind="stable")
    return frames


def report_payload(
    engine, observer=None, output=None, tearsheet=False, initial_equity=None
):
    frames = native_reports(engine)
    if output:
        for name, frame in frames.items():
            frame.to_csv(Path(output) / f"{name}.csv")
    native = engine.get_result() if hasattr(engine, "get_result") else None
    stats = (
        {"pnls": native.stats_pnls, "returns": native.stats_returns} if native else None
    )
    curve = list(observer.equity) if observer else []
    if curve and initial_equity is not None:
        stamp = pd.Timestamp(curve[0]["timestamp"]) - pd.Timedelta(1, unit="ns")
        curve.insert(
            0,
            {
                "timestamp": stamp.isoformat(),
                "equity": initial_equity,
                "cash_total": initial_equity,
                "cash_available": initial_equity,
                "position_value": 0.0,
                "initial_capital_anchor": True,
            },
        )
    # Drawdown and Sharpe use native statistic implementations with the explicit
    # marked-equity series, separately from native 252-day per-position returns.
    chart_stats = {"max_drawdown": None, "sharpe_ratio": None}
    if len(curve) > 2:
        series = pd.Series(
            [p["equity"] for p in curve],
            index=pd.to_datetime(
                [p["timestamp"] for p in curve], format="ISO8601", utc=True
            ),
        )
        series = series[~series.index.duplicated(keep="last")]
        returns = series.pct_change().dropna()
        if (series > 0).all() and len(returns) > 1:
            raw = {int(t.value): float(v) for t, v in returns.items()}
            chart_stats["max_drawdown"] = abs(
                pyo3.MaxDrawdown().calculate_from_returns(raw)
            )
            # Native Sharpe downsamples intraday returns to daily bins internally.
            # Crypto uses 365 days; fewer than two daily bins remains undefined.
            chart_stats["sharpe_ratio"] = pyo3.SharpeRatio(
                period=365
            ).calculate_from_returns(raw)
    accounts = {
        str(a.id): {str(c): str(v) for c, v in a.balances_total().items()}
        for a in engine.cache.accounts()
    }
    chart_bars = []
    if observer and observer.bars:
        from nautilus_trader.indicators import SimpleMovingAverage

        for key, group in pd.DataFrame(observer.bars).groupby(
            "instrument_id", sort=False
        ):
            group = group.copy()
            average = SimpleMovingAverage(20)
            sma = []
            for value in group.close:
                average.update_raw(float(value))
                sma.append(average.value if average.initialized else None)
            group["sma20"] = sma
            stamps = pd.to_datetime(group.timestamp, format="ISO8601", utc=True)
            seconds = stamps.diff().dt.total_seconds()
            cadence = seconds.dropna().median()
            import numpy as np

            returns = np.log(group.close / group.close.shift())
            returns[seconds.ne(cadence)] = float("nan")
            group["realized_volatility20"] = (
                returns.rolling(20).std(ddof=1) * np.sqrt(365 * 86400 / cadence)
                if cadence > 0
                else None
            )
            chart_bars.extend(group.to_dict(orient="records"))
    payload = {
        "native_statistics": stats,
        "chart_statistics": chart_stats,
        "metric_conventions": "Native reports/P&L; marked-equity Sharpe uses native daily bins and 365-day year (undefined for fewer than two days). Drawdown uses the observation series. Native engine return statistics retain their own 252-day/per-position convention. No fabricated FX conversion.",
        "reports": {
            k: clean(v.reset_index().to_dict(orient="records"))
            for k, v in frames.items()
        },
        "accounts": accounts,
        "equity_curve": curve,
        "bars": chart_bars,
    }
    if tearsheet and output:
        from nautilus_trader.analysis.tearsheet import create_tearsheet

        create_tearsheet(engine, output_path=str(Path(output) / "tearsheet.html"))
        payload["tearsheet"] = "tearsheet.html"
    return clean(payload)
