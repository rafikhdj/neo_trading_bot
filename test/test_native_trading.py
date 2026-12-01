"""Native engine integration tests: no Kraken account, credentials or orders."""

import asyncio
import json
from pathlib import Path
import shutil
import socket
import subprocess
import time

import msgspec
import numpy as np
import pandas as pd
import pytest
import redis

from nautilus_trader.backtest.config import (
    BacktestRunConfig,
    BacktestEngineConfig,
    BacktestDataConfig,
    BacktestVenueConfig,
)
from nautilus_trader.config import (
    StrategyConfig,
    ImportableStrategyConfig,
    LoggingConfig,
)
from nautilus_trader.model.data import QuoteTick, Bar
from nautilus_trader.model.enums import OrderSide, TimeInForce
from nautilus_trader.model.instruments import CurrencyPair
from nautilus_trader.trading.strategy import Strategy

from test.native_fixtures import (
    instrument_for,
    native_data,
    select_data,
    history,
    RULES,
)
from trading.data import catalog, import_parquet, get_instrument
from trading.backtesting import execute, research_config, validate_run
from trading.strategy import SignalConfig, SignalStrategy
from trading.sessions import Sessions
from trading.storage import atomic_json
from strategies import get_strategies


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Real HTTP forbidden in tests")

    monkeypatch.setattr("requests.sessions.Session.request", forbidden)
    monkeypatch.setenv("KRAKEN_API_KEY", "read-only-must-not-be-used")
    monkeypatch.delenv("KRAKEN_LIVE_API_KEY", raising=False)
    monkeypatch.delenv("KRAKEN_LIVE_API_SECRET", raising=False)


@pytest.fixture
def native_catalog(tmp_path):
    path = tmp_path / "catalog"
    instrument = instrument_for(RULES, 0.0025)
    definition = CurrencyPair.to_dict(instrument)
    definition["info"] = {"leverage_buy": [2, 3], "leverage_sell": [2, 3]}
    instrument = CurrencyPair.from_dict(definition)
    store = catalog(path)
    store.write_data([instrument])
    _, bars, _ = native_data(select_data(history()), instrument, 0)
    store.write_data(bars)
    return path, instrument


def test_native_backtest_reports_and_tearsheet(native_catalog, tmp_path):
    path, instrument = native_catalog
    result = execute(
        research_config("moving_average", str(instrument.id), path=path),
        tmp_path / "run",
    )
    assert result["status"] == "completed"
    assert len(result["reports"]["fills"]) == 2
    assert result["reports"]["fills"][0]["order_side"] == "BUY"
    assert result["reports"]["fills"][1]["order_side"] == "SELL"
    assert (tmp_path / "run" / "tearsheet.html").is_file()
    assert len(result["bars"]) == 100
    assert result["chart_statistics"]["max_drawdown"] >= 0
    assert (
        result["chart_statistics"]["sharpe_ratio"] is None
    )  # native daily bins, less than one day
    assert (
        json.loads((tmp_path / "run" / "result.json").read_text())["engine"]
        == "nautilus_trader"
    )


def test_last_bar_fill_updates_observed_equity_from_native_account(
    native_catalog, tmp_path
):
    path, instrument = native_catalog
    frame = history().iloc[:31].copy()
    frame["timestamp"] += pd.Timedelta(days=40)
    for column in ("open", "close"):
        frame[column] = 100.0
    frame["high"] = 102.0
    frame["low"] = 99.0
    frame.loc[frame.index[-1], "close"] = 101.0
    _, bars, _ = native_data(frame, instrument)
    catalog(path).write_data(bars)
    result = execute(
        research_config(
            "moving_average",
            str(instrument.id),
            path=path,
            parameters={"short_window": 1, "long_window": 30},
            start=(frame.timestamp.iloc[0] + pd.Timedelta(minutes=5)).isoformat(),
        ),
        tmp_path / "last-bar",
        tearsheet=False,
    )
    assert len(result["reports"]["fills"]) == 1
    native = result["accounts"]["KRAKEN-001"]
    expected = float(native["EUR"].split()[0]) + float(native["BTC"].split()[0]) * 101
    assert result["equity_curve"][-1]["equity"] == pytest.approx(expected)
    assert expected < 50


@pytest.mark.parametrize("name", sorted(get_strategies()))
def test_all_twelve_keep_the_exact_quantitative_signals(name, native_catalog, tmp_path):
    path, instrument = native_catalog
    # Enough complete hourly history to exercise the larger warmups too.
    count = 1100
    close = 100 + np.arange(count) * 0.02 + np.sin(np.arange(count) / 18)
    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range(
                "2026-02-01", periods=count, freq="5min", tz="UTC"
            ),
            "open": close,
            "high": close + 1,
            "low": close - 1,
            "close": close,
            "volume": 1.0,
        }
    )
    _, bars, _ = native_data(select_data(frame), instrument, 0)
    catalog(path).write_data(bars)
    result = execute(
        research_config(
            name,
            str(instrument.id),
            path=path,
            start="2026-02-01T00:05:00Z",
            end=(frame.timestamp.iloc[-1] + pd.Timedelta(minutes=5)).isoformat(),
        ),
        tmp_path / name,
        tearsheet=False,
    )
    signals = next(iter(result["signals"].values()))
    fn = get_strategies()[name]["function"]
    expected = [int(fn(frame.iloc[: index + 1])) for index in range(count)]
    assert [s["signal"] for s in signals] == expected
    assert "SHORT" not in [p.get("entry") for p in result["reports"]["positions"]]


class ProbeConfig(StrategyConfig, frozen=True):
    instrument_id: str
    side: str = "BUY"
    quantity: float = 0.1
    order_type: str = "MARKET"


class ProbeStrategy(Strategy):
    def on_start(self):
        from nautilus_trader.model.identifiers import InstrumentId

        self.instrument = self.cache.instrument(
            InstrumentId.from_str(self.config.instrument_id)
        )
        self.subscribe_quote_ticks(self.instrument.id)
        self.sent = False

    def on_quote_tick(self, tick):
        if self.sent:
            return
        self.sent = True
        side = OrderSide.BUY if self.config.side == "BUY" else OrderSide.SELL
        qty = self.instrument.make_qty(self.config.quantity)
        if self.config.order_type == "LIMIT":
            order = self.order_factory.limit(
                self.instrument.id,
                side,
                qty,
                self.instrument.make_price(101),
                time_in_force=TimeInForce.IOC,
            )
        else:
            order = self.order_factory.market(self.instrument.id, side, qty)
        self.submit_order(order)


def quote_run(
    tmp_path,
    *,
    side="BUY",
    account="CASH",
    order_type="MARKET",
    quantity=0.1,
    liquidity=0.04,
    multi=False,
):
    from nautilus_trader.model.data import QuoteTick
    from nautilus_trader.model.objects import Price, Quantity

    path = tmp_path / "ticks"
    store = catalog(path)
    definitions = []
    for symbol in ["BTC/EUR", "ETH/EUR"] if multi else ["BTC/EUR"]:
        raw = CurrencyPair.to_dict(instrument_for(RULES, 0))
        raw.update(
            id=f"{symbol}.SIM",
            raw_symbol=symbol.replace("/", ""),
            base_currency=symbol.split("/")[0],
            margin_init="1",
            margin_maint=".5",
        )
        instrument = CurrencyPair.from_dict(raw)
        definitions.append(instrument)
        store.write_data([instrument])
        ticks = [
            QuoteTick(
                instrument.id,
                Price(99, 8),
                Price(100, 8),
                Quantity(liquidity, 8),
                Quantity(liquidity, 8),
                int(pd.Timestamp("2026-01-01", tz="UTC").value) + i * 1_000_000_000,
                int(pd.Timestamp("2026-01-01", tz="UTC").value) + i * 1_000_000_000,
            )
            for i in range(3)
        ]
        store.write_data(ticks)
    config = BacktestRunConfig(
        venues=[
            BacktestVenueConfig(
                name="SIM",
                oms_type="HEDGING",
                account_type=account,
                base_currency="EUR" if account == "MARGIN" else None,
                starting_balances=["1000 EUR"],
                default_leverage=2 if account == "MARGIN" else 1,
                liquidity_consumption=True,
            )
        ],
        data=[
            BacktestDataConfig(
                catalog_path=str(path),
                data_cls="nautilus_trader.model.data:QuoteTick",
                instrument_id=i.id,
            )
            for i in definitions
        ],
        engine=BacktestEngineConfig(
            logging=LoggingConfig(bypass_logging=True),
            strategies=[
                ImportableStrategyConfig(
                    strategy_path="test.test_native_trading:ProbeStrategy",
                    config_path="test.test_native_trading:ProbeConfig",
                    config={
                        "instrument_id": str(i.id),
                        "side": side,
                        "quantity": quantity,
                        "order_type": order_type,
                        "order_id_tag": str(n),
                    },
                )
                for n, i in enumerate(definitions)
            ],
        ),
    )
    return execute(config, tmp_path / "experiment", tearsheet=False)


def test_native_cash_forbids_unfunded_short(tmp_path):
    result = quote_run(tmp_path, side="SELL")
    assert not result["reports"]["fills"]
    assert result["reports"]["orders"][0]["status"] in {"DENIED", "REJECTED"}


def test_native_margin_can_short_without_changing_our_twelve(tmp_path):
    result = quote_run(tmp_path, side="SELL", account="MARGIN", liquidity=1)
    assert result["reports"]["fills"][0]["order_side"] == "SELL"
    assert result["reports"]["positions"][0]["side"] == "SHORT"


def test_native_limit_ioc_partial_execution(tmp_path):
    result = quote_run(tmp_path, order_type="LIMIT")
    assert result["reports"]["fills"]
    total = sum(float(f["last_qty"]) for f in result["reports"]["fills"])
    assert 0 < total < 0.1
    assert result["reports"]["orders"][0]["status"] == "CANCELED"


def test_native_simultaneous_multi_asset_positions(tmp_path):
    result = quote_run(tmp_path, account="MARGIN", multi=True, liquidity=1)
    assert len(result["reports"]["positions"]) == 2
    assert len({p["instrument_id"] for p in result["reports"]["positions"]}) == 2


class BookProbeStrategy(ProbeStrategy):
    def on_start(self):
        from nautilus_trader.model.identifiers import InstrumentId
        from nautilus_trader.model.enums import BookType

        self.instrument = self.cache.instrument(
            InstrumentId.from_str(self.config.instrument_id)
        )
        self.sent = False
        self.subscribe_order_book_deltas(self.instrument.id, BookType.L2_MBP)

    def on_order_book_deltas(self, data):
        book = self.cache.order_book(self.instrument.id)
        if self.sent or book is None or book.best_ask_price() is None:
            return
        self.sent = True
        self.submit_order(
            self.order_factory.limit(
                self.instrument.id,
                OrderSide.BUY,
                self.instrument.make_qty(0.1),
                self.instrument.make_price(100),
                time_in_force=TimeInForce.IOC,
            )
        )


def test_native_l2_book_liquidity_limits_fills(tmp_path):
    from nautilus_trader.model.data import OrderBookDelta, BookOrder
    from nautilus_trader.model.enums import BookAction, RecordFlag
    from nautilus_trader.model.objects import Price, Quantity

    instrument = instrument_for()
    path = tmp_path / "book"
    store = catalog(path)
    store.write_data([instrument])
    stamp = int(pd.Timestamp("2026-01-01", tz="UTC").value)
    deltas = [
        OrderBookDelta.clear(instrument.id, 0, stamp, stamp),
        OrderBookDelta(
            instrument.id,
            BookAction.ADD,
            BookOrder(OrderSide.BUY, Price(99, 8), Quantity(1, 8), 2),
            int(RecordFlag.F_LAST),
            1,
            stamp + 1,
            stamp + 1,
        ),
        OrderBookDelta(
            instrument.id,
            BookAction.ADD,
            BookOrder(OrderSide.SELL, Price(100, 8), Quantity(0.04, 8), 1),
            int(RecordFlag.F_LAST),
            2,
            stamp + 2,
            stamp + 2,
        ),
    ]
    store.write_data(deltas)
    config = BacktestRunConfig(
        venues=[
            BacktestVenueConfig(
                name="KRAKEN",
                oms_type="NETTING",
                account_type="CASH",
                starting_balances=["1000 EUR"],
                book_type="L2_MBP",
                liquidity_consumption=True,
            )
        ],
        data=[
            BacktestDataConfig(
                catalog_path=str(path),
                data_cls="nautilus_trader.model.data:OrderBookDelta",
                instrument_id=instrument.id,
            )
        ],
        engine=BacktestEngineConfig(
            logging=LoggingConfig(bypass_logging=True),
            strategies=[
                ImportableStrategyConfig(
                    strategy_path="test.test_native_trading:BookProbeStrategy",
                    config_path="test.test_native_trading:ProbeConfig",
                    config={"instrument_id": str(instrument.id)},
                )
            ],
        ),
    )
    result = execute(config, tmp_path / "l2", tearsheet=False)
    assert sum(
        float(fill["last_qty"]) for fill in result["reports"]["fills"]
    ) == pytest.approx(0.04)


def test_native_risk_cash_leverage_and_unverified_kraken_margin(native_catalog):
    path, instrument = native_catalog
    for account, leverage in [("CASH", 2), ("MARGIN", 5), ("MARGIN", 2)]:
        with pytest.raises(ValueError):
            validate_run(
                research_config(
                    "moving_average",
                    str(instrument.id),
                    path=path,
                    account_type=account,
                    leverage=leverage,
                )
            )


def test_refreshed_instrument_rates_are_the_ones_used_by_native_engine(
    native_catalog, tmp_path
):
    path, instrument = native_catalog
    values = CurrencyPair.to_dict(instrument)
    values.update(
        ts_init=instrument.ts_init + 1,
        ts_event=instrument.ts_event + 1,
        margin_init="1",
        margin_maint=".8",
    )
    fresh = CurrencyPair.from_dict(values)
    catalog(path).write_data([fresh])
    result = execute(
        research_config(
            "moving_average",
            str(instrument.id),
            path=path,
            account_type="MARGIN",
            leverage=2,
        ),
        tmp_path / "fresh",
        tearsheet=False,
    )
    definition = next(i for i in result["instruments"] if i["id"] == str(instrument.id))
    assert definition["margin_init"] == "1" and definition["margin_maint"] == "0.8"


def test_import_integrity_preserves_gaps_and_refuses_overlap(native_catalog, tmp_path):
    path, instrument = native_catalog
    frame = history()
    frame["timestamp"] += pd.Timedelta(days=20)
    frame = frame.drop(50)
    source = tmp_path / "old.parquet"
    frame.to_parquet(source, index=False)
    before = source.read_bytes()
    result = import_parquet(source, str(instrument.id), 5, path)
    assert result["rows"] == 99 and result["gaps"] == 1
    assert source.read_bytes() == before
    with pytest.raises(ValueError, match="overlaps"):
        import_parquet(source, str(instrument.id), 5, path)


def test_paper_profiles_are_independent_and_live_cannot_activate_implicitly(
    native_catalog, tmp_path
):
    path, instrument = native_catalog
    manager = Sessions(tmp_path / "sessions")
    one = manager.create(
        "moving_average",
        str(instrument.id),
        catalog=path,
        parameters={"short_window": 3, "long_window": 6},
    )
    two = manager.create(
        "moving_average", str(instrument.id), catalog=path, mode="live"
    )
    assert one != two
    assert manager.snapshot()[one]["config"]["parameters"]["short_window"] == 3
    assert manager.snapshot()[two]["status"] == "stopped"
    with pytest.raises(ValueError):
        manager.command(two, "activate")
    with pytest.raises(ValueError):
        manager.directory("../../.env")


@pytest.fixture(scope="module")
def redis_server(tmp_path_factory):
    binary = shutil.which("redis-server")
    if not binary:
        pytest.fail(
            "redis-server is required for native persistence integration tests; see installation guide"
        )
    directory = tmp_path_factory.mktemp("native-redis")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen(
        [
            binary,
            "--bind",
            "127.0.0.1",
            "--port",
            str(port),
            "--dir",
            str(directory),
            "--appendonly",
            "yes",
            "--appendfsync",
            "always",
            "--save",
            "",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    client = redis.Redis(host="127.0.0.1", port=port)
    try:
        for _ in range(100):
            try:
                client.ping()
                break
            except redis.ConnectionError:
                time.sleep(0.02)
        yield port
    finally:
        process.terminate()
        process.wait(timeout=10)


def test_native_runtime_default_disabled_and_readonly_keys_are_never_reused(
    native_catalog, tmp_path, redis_server
):
    from trading.runtime import build_node

    path, instrument = native_catalog
    profile = {
        "strategy": "moving_average",
        "instrument_id": str(instrument.id),
        "catalog": str(path),
        "mode": "live",
        "redis_port": redis_server,
    }
    with pytest.raises(ValueError, match="Dedicated"):
        asyncio.run(_build(profile, tmp_path / "live"))


async def _build(profile, path):
    from trading.runtime import build_node

    return build_node(profile, path, asyncio.get_running_loop())


def test_reports_accept_mixed_iso_fractional_account_timestamps(monkeypatch):
    from types import SimpleNamespace
    from trading import reporting

    monkeypatch.setattr(reporting, "native_reports", lambda engine: {})
    engine = SimpleNamespace(cache=SimpleNamespace(accounts=lambda: []))
    observer = SimpleNamespace(
        bars=[],
        equity=[
            {"timestamp": "2026-12-01T10:00:00+00:00", "equity": 50.0},
            {"timestamp": "2026-12-01T10:05:00+00:00", "equity": 50.1},
            {"timestamp": "2026-12-01T10:05:00.844045+00:00", "equity": 49.9},
        ],
    )
    result = reporting.report_payload(engine, observer, None, False)
    assert result["equity_curve"] == observer.equity
    assert result["chart_statistics"]["max_drawdown"] > 0
