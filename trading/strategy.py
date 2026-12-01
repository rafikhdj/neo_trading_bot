"""The twelve unchanged quantitative functions, driven by native closed Bar events."""

from .storage import ConfigurationError
from collections import deque
from decimal import Decimal, ROUND_DOWN
import inspect

import pandas as pd
from nautilus_trader.config import StrategyConfig
from nautilus_trader.model.data import BarType
from nautilus_trader.model.enums import OrderSide, TimeInForce
from nautilus_trader.trading.strategy import Strategy

from strategies import get_strategies


class SignalConfig(StrategyConfig, frozen=True):
    strategy_name: str
    bar_type: str
    parameters: dict = {}
    position_size: float = 0.1
    # Real-time nodes always require explicit activation after reconciliation.
    enabled: bool = True
    real_time: bool = False
    max_data_age_seconds: float = 900
    max_order_notional: float = 100
    max_capital: float = 1000
    max_daily_loss: float = 25
    max_drawdown: float = 0.2
    kill_file: str | None = None
    minimum_notional: float | None = None
    historical_bars_open_stamped: bool = False


class SignalStrategy(Strategy):
    def __init__(self, config: SignalConfig):
        super().__init__(config)
        self.spec = get_strategies()[config.strategy_name]
        if self.spec.get("error"):
            raise ConfigurationError(
                "Strategy module unavailable; no execution allowed."
            )
        inspect.signature(self.spec["function"]).bind(
            pd.DataFrame(), **config.parameters
        )
        self.kind = BarType.from_str(config.bar_type)
        self.minutes = int(self.kind.spec.timedelta.total_seconds() // 60)
        if (
            config.strategy_name not in {"moving_average", "rsi", "momentum"}
            and self.minutes != 5
        ):
            raise ConfigurationError(
                "This strategy assumes 5-minute input; its quantitative assumptions are unchanged."
            )
        if not 0 < config.position_size <= 1:
            raise ConfigurationError("position_size must be in (0, 1].")
        for value in (
            config.max_data_age_seconds,
            config.max_order_notional,
            config.max_capital,
            config.max_daily_loss,
        ):
            if not 0 < value < float("inf"):
                raise ConfigurationError("Finite positive risk limits required.")
        if not 0 < config.max_drawdown <= 1:
            raise ConfigurationError("Invalid drawdown limit.")
        self.history = deque(
            maxlen=max(
                2000,
                self.spec["warmup"] * 2,
                int(config.parameters.get("long_window", 0)) + 1,
                int(config.parameters.get("lookback", 0)) + 1,
                int(config.parameters.get("period", 0)) + 1,
            )
        )
        self.last_bar = 0
        self.activated_at = 0
        self.active = config.enabled and not config.real_time
        self.reason = "Disabled on startup" if config.real_time else None
        self.signals = []
        self.guard = None
        self.warming = False
        self.historical_pending = []

    def on_start(self):
        self.instrument = self.cache.instrument(self.kind.instrument_id)
        if self.instrument is None:
            self.stop()
            return
        self.subscribe_bars(self.kind)
        if self.config.real_time:
            self.subscribe_quote_ticks(self.instrument.id)
            self.active = False
            self.activated_at = self.clock.timestamp_ns()
            self.request_history()

    def request_history(self):
        self.warming = True
        self.historical_pending = []
        external = BarType.from_str(str(self.kind).replace("-INTERNAL", "-EXTERNAL"))
        self.request_bars(
            external,
            start=pd.Timestamp.now(tz="UTC").to_pydatetime()
            - pd.Timedelta(minutes=self.minutes * self.history.maxlen),
            limit=720,
            callback=self.history_loaded,
        )

    def on_historical_data(self, data):
        if (
            hasattr(data, "bar_type")
            and data.bar_type.instrument_id == self.kind.instrument_id
            and data.bar_type.spec == self.kind.spec
        ):
            data = self._closed_event(data)
            if data.ts_event <= self.clock.timestamp_ns():
                self.historical_pending.append(self.record(data))

    def history_loaded(self, request_id):
        # Merge historical inputs only, never evaluate or replay their signals.
        rows = {r["timestamp"]: r for r in [*self.history, *self.historical_pending]}
        ordered = sorted(rows.values(), key=lambda r: r["timestamp"])
        step = pd.Timedelta(minutes=self.minutes)
        cut = 0
        for index in range(1, len(ordered)):
            if ordered[index]["timestamp"] - ordered[index - 1]["timestamp"] != step:
                cut = index
        self.history.clear()
        self.history.extend(ordered[cut:])
        if self.history:
            self.last_bar = int((self.history[-1]["timestamp"] + step).value)
        self.historical_pending = []
        self.warming = False

    def _closed_event(self, bar):
        if not self.config.historical_bars_open_stamped or not str(
            bar.bar_type
        ).endswith("-EXTERNAL"):
            return bar
        from nautilus_trader.model.data import Bar

        close = bar.ts_event + self.minutes * 60 * 1_000_000_000
        return Bar(
            self.kind,
            bar.open,
            bar.high,
            bar.low,
            bar.close,
            bar.volume,
            close,
            max(close, bar.ts_init),
        )

    def record(self, bar):
        return {
            "timestamp": pd.Timestamp(bar.ts_event, unit="ns", tz="UTC")
            - pd.Timedelta(minutes=self.minutes),
            "open": bar.open.as_double(),
            "high": bar.high.as_double(),
            "low": bar.low.as_double(),
            "close": bar.close.as_double(),
            "volume": bar.volume.as_double(),
        }

    def _append(self, bar):
        if bar.ts_event <= self.last_bar:
            return False
        self.last_bar = bar.ts_event
        self.history.append(self.record(bar))
        return True

    def activate(self):
        if self.guard is None or not self.guard.ready(self):
            raise ConfigurationError("Reconciliation/risk checks have not passed.")
        latest = self.cache.bar(self.kind)
        if latest is None or not self.guard.check(self, latest):
            raise ConfigurationError(
                "Current data or financial risk checks have not passed."
            )
        self.activated_at = self.clock.timestamp_ns()
        self.active = True
        self.reason = None

    def pause(self, reason="Manual pause"):
        self.active = False
        self.reason = reason
        if (
            self.config.real_time
            and self.guard is not None
            and reason not in {"Stopped", "Test stop"}
        ):
            import json

            self.cache.add(
                "neo-incident",
                json.dumps(
                    {"reason": reason, "timestamp": self.clock.utc_now().isoformat()}
                ).encode(),
            )

    def on_bar(self, bar):
        if self.config.real_time and bar.ts_event > self.clock.timestamp_ns():
            return
        if (
            self.config.real_time
            and self.last_bar
            and bar.ts_event - self.last_bar > self.minutes * 60 * 1_000_000_000
        ):
            self.history.clear()
            self.pause("Market data gap; warmup and manual activation required")
            self.request_history()
        if not self._append(bar):
            return
        frame = pd.DataFrame(self.history)
        signal = self.spec["function"](frame, **self.config.parameters)
        self.signals.append(
            {"timestamp": frame.timestamp.iloc[-1].isoformat(), "signal": int(signal)}
        )
        if not self.active:
            return
        if self.config.real_time:
            age = (self.clock.timestamp_ns() - bar.ts_event) / 1e9
            if (
                bar.ts_event <= self.activated_at
                or age < 0
                or age > self.config.max_data_age_seconds
            ):
                return  # missed/historical signals are never replayed
            if self.guard is None or not self.guard.check(self, bar):
                self.pause("Risk, connectivity or reconciliation blocked trading")
                return
        if self.cache.orders_open(strategy_id=self.id) or self.cache.orders_inflight(
            strategy_id=self.id
        ):
            return
        positions = self.cache.positions_open(
            strategy_id=self.id, instrument_id=self.instrument.id
        )
        if signal == -1 and positions:
            # -1 means exit, never open a short. Do not use cancel_all_orders venue-wide.
            for position in positions:
                if self.config.real_time:
                    quote = self.cache.quote_tick(self.instrument.id)
                    minimum = self.config.minimum_notional or 0
                    if (
                        quote is None
                        or float(position.quantity) * quote.bid_price.as_double()
                        < minimum
                    ):
                        self.pause(
                            "Exit below market minimum; no invalid order submitted"
                        )
                        return
                self.close_position(
                    position, reduce_only=False
                )  # Kraken spot CASH has no reduce-only flag.
        elif signal == 1 and not positions:
            account = self.cache.account_for_venue(self.instrument.id.venue)
            free = account.balance_free(self.instrument.quote_currency)
            if free is None:
                return
            notional = free.as_double() * self.config.position_size
            if self.config.real_time:
                notional = min(
                    notional, self.config.max_order_notional, self.config.max_capital
                )
            price = bar.close.as_double()
            if self.config.real_time:
                quote = self.cache.quote_tick(self.instrument.id)
                if quote is None:
                    return
                price = quote.ask_price.as_double()
            fee = max(float(self.instrument.taker_fee), 0)
            size = Decimal(str(notional / (price * (1 + fee))))
            increment = Decimal(str(self.instrument.size_increment))
            size = (size / increment).to_integral_value(rounding=ROUND_DOWN) * increment
            if size <= 0 or (
                self.instrument.min_quantity
                and size < Decimal(str(self.instrument.min_quantity))
            ):
                return
            minimum = self.config.minimum_notional
            if self.instrument.min_notional:
                minimum = max(minimum or 0, self.instrument.min_notional.as_double())
            if minimum and size * Decimal(str(price)) < Decimal(str(minimum)):
                return
            self.submit_order(
                self.order_factory.market(
                    self.instrument.id,
                    OrderSide.BUY,
                    self.instrument.make_qty(size),
                    time_in_force=TimeInForce.GTC,
                )
            )

    def on_save(self):
        # Native cache persists orders/accounts/positions. Only indicator state goes here.
        import json
        from .storage import clean

        return {
            "source_hash": self.spec["source_hash"].encode(),
            "history": json.dumps(clean(list(self.history))).encode(),
            "last_bar": str(self.last_bar).encode(),
        }

    def on_order_denied(self, event):
        if self.config.real_time:
            self.pause("Native order denied; manual investigation required")

    def on_order_rejected(self, event):
        if self.config.real_time:
            self.pause("Native order rejected; manual investigation required")

    def on_load(self, state):
        import json

        self.active = False
        self.reason = "Restart requires manual activation"
        if state.get("source_hash", b"").decode() != self.spec["source_hash"]:
            self.reason = "Strategy source changed; revalidation required"
            return
        records = json.loads(state.get("history", b"[]"))
        for record in records:
            record["timestamp"] = pd.Timestamp(record["timestamp"])
        self.history.extend(records)
        self.last_bar = int(state.get("last_bar", b"0"))
