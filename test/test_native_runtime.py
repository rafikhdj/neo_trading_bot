"""Native sandbox + fake public feed + temporary real Redis, never Kraken."""

import asyncio
from decimal import Decimal
import json
from pathlib import Path
from uuid import uuid4

import pandas as pd
import pytest
from nautilus_trader.common.providers import InstrumentProvider
from nautilus_trader.live.data_client import LiveMarketDataClient
from nautilus_trader.live.factories import LiveDataClientFactory
from nautilus_trader.model.data import Bar, QuoteTick
from nautilus_trader.model.identifiers import ClientId, Venue
from nautilus_trader.model.objects import Price, Quantity

from test.test_native_trading import native_catalog, redis_server, offline
from trading.runtime import build_node, RecoverableSandboxFactory, dispose_node
from strategies import get_strategies


class Feed(LiveMarketDataClient):
    async def _connect(self):
        self._set_connected(True)

    async def _disconnect(self):
        self._set_connected(False)

    async def _subscribe_bars(self, command):
        pass

    async def _subscribe_quote_ticks(self, command):
        pass

    async def _subscribe_trade_ticks(self, command):
        pass

    async def _request_bars(self, request):
        self._handle_bars(
            request.bar_type, [], request.id, request.start, request.end, request.params
        )


class FeedFactory(LiveDataClientFactory):
    latest = None

    @staticmethod
    def create(loop, name, config, msgbus, cache, clock):
        client = Feed(
            loop,
            ClientId(name),
            Venue("KRAKEN"),
            msgbus,
            cache,
            clock,
            InstrumentProvider(),
        )
        FeedFactory.latest = client
        return client


async def start(profile, directory):
    node, strategy, observer = build_node(
        profile, directory, asyncio.get_running_loop(), data_factory=FeedFactory
    )
    task = asyncio.create_task(node.run_async())
    for _ in range(150):
        if strategy.is_running:
            break
        await asyncio.sleep(0.02)
    assert strategy.is_running
    assert not strategy.active
    return node, strategy, observer, task


async def stop(node, strategy, task):
    strategy.pause("Test stop")
    node.trader.save()
    await node.stop_async()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    dispose_node(node)
    await asyncio.sleep(0.05)


async def seed(node, strategy):
    # Pretend activation occurred before the next arriving closed candle.
    # Bars use historical ts_event and current receive ts_init, as a real delayed bar does.
    end = pd.Timestamp.now(tz="UTC").floor("5min") - pd.Timedelta(minutes=10)
    now = node.kernel.clock.timestamp_ns()
    for index in range(40):
        ts = int((end - pd.Timedelta(minutes=(39 - index) * 5)).value)
        bar = Bar(
            strategy.kind,
            Price(100 + index, 8),
            Price(101 + index, 8),
            Price(99 + index, 8),
            Price(100 + index, 8),
            Quantity(1, 8),
            ts,
            now,
        )
        node.kernel.cache.add_bar(bar)
        strategy.on_historical_data(bar)
    strategy.history_loaded(None)
    FeedFactory.latest._handle_data(
        QuoteTick(
            strategy.instrument.id,
            Price(139, 8),
            Price(140, 8),
            Quantity(1, 8),
            Quantity(1, 8),
            now,
            now,
        )
    )
    await asyncio.sleep(0.05)
    strategy.guard.reconciled = True
    strategy.activate()
    strategy.activated_at = strategy.last_bar
    return end


async def buy(node, strategy, end):
    feed = FeedFactory.latest
    now = node.kernel.clock.timestamp_ns()
    quote = QuoteTick(
        strategy.instrument.id,
        Price(139, 8),
        Price(140, 8),
        Quantity(1, 8),
        Quantity(1, 8),
        now,
        now,
    )
    feed._handle_data(quote)
    await asyncio.sleep(0.05)
    ts = int((end + pd.Timedelta(minutes=5)).value)
    bar = Bar(
        strategy.kind,
        Price(140, 8),
        Price(141, 8),
        Price(139, 8),
        Price(140, 8),
        Quantity(1, 8),
        ts,
        now + 1,
    )
    feed._handle_data(bar)
    await asyncio.sleep(0.1)
    return bar


def profile_for(native_catalog, port):
    path, instrument = native_catalog
    return {
        "mode": "paper",
        "strategy": "moving_average",
        "instrument_id": str(instrument.id),
        "strategy_hash": get_strategies()["moving_average"]["source_hash"],
        "catalog": str(path),
        "capital": 50.0,
        "redis_port": port,
    }


def test_native_sandbox_fill_duplicate_guard_and_persistent_restart(
    native_catalog, redis_server, tmp_path
):
    async def scenario():
        profile = profile_for(native_catalog, redis_server)
        directory = tmp_path / uuid4().hex
        directory.mkdir()
        node, strategy, observer, task = await start(profile, directory)
        try:
            end = await seed(node, strategy)
            bar = await buy(node, strategy, end)
            assert strategy.active, strategy.reason
            orders = node.cache.orders()
            assert len(orders) == 1
            assert orders[0].is_closed
            account = node.cache.account_for_venue(Venue("KRAKEN"))
            cash = account.balance_total(strategy.instrument.quote_currency).as_double()
            held = account.balance_total(strategy.instrument.base_currency).as_double()
            assert cash < 50 and held > 0
            assert len(node.cache.positions_open()) == 1
            FeedFactory.latest._handle_data(bar)
            await asyncio.sleep(0.05)
            assert len(node.cache.orders()) == 1
        finally:
            await stop(node, strategy, task)
        # Same native Redis trader namespace, no account reconstructed by Neo.
        node, strategy, observer, task = await start(profile, directory)
        try:
            assert not strategy.active
            account = node.cache.account_for_venue(Venue("KRAKEN"))
            assert (
                account.balance_total(strategy.instrument.quote_currency).as_double()
                == cash
            )
            assert (
                account.balance_total(strategy.instrument.base_currency).as_double()
                == held
            )
            assert len(node.cache.positions_open()) == 1
            assert len(node.cache.orders()) == 1
            assert strategy.last_bar == bar.ts_event
        finally:
            await stop(node, strategy, task)

    asyncio.run(scenario())


def test_kill_stale_data_and_disconnect_block_activation(
    native_catalog, redis_server, tmp_path
):
    async def scenario():
        directory = tmp_path / uuid4().hex
        directory.mkdir()
        node, strategy, observer, task = await start(
            profile_for(native_catalog, redis_server), directory
        )
        try:
            await seed(node, strategy)
            strategy.pause()
            directory.joinpath("kill").touch()
            with pytest.raises(ValueError):
                strategy.activate()
            assert not strategy.active and not node.cache.orders()
            directory.joinpath("kill").unlink()
            strategy.last_bar = 1
            with pytest.raises(ValueError):
                strategy.activate()
            assert not node.cache.orders()
        finally:
            await stop(node, strategy, task)

    asyncio.run(scenario())


def test_data_gap_pauses_and_does_not_replay_missed_signals(
    native_catalog, redis_server, tmp_path
):
    async def scenario():
        directory = tmp_path / uuid4().hex
        directory.mkdir()
        node, strategy, observer, task = await start(
            profile_for(native_catalog, redis_server), directory
        )
        try:
            end = await seed(node, strategy)
            now = node.kernel.clock.timestamp_ns()
            # Missing one 5-minute input; native event is a closed but delayed bar.
            raw_open = int((end + pd.Timedelta(minutes=10)).value)
            bar = Bar(
                strategy.kind,
                Price(141, 8),
                Price(142, 8),
                Price(140, 8),
                Price(141, 8),
                Quantity(1, 8),
                raw_open,
                now,
            )
            FeedFactory.latest._handle_data(bar)
            await asyncio.sleep(0.05)
            assert not strategy.active
            assert len(strategy.history) == 1
            assert not node.cache.orders()
        finally:
            await stop(node, strategy, task)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "kind", ["loss", "drawdown", "source", "disconnected", "storage"]
)
def test_activation_risk_failures_never_send_orders(
    kind, native_catalog, redis_server, tmp_path
):
    async def scenario():
        directory = tmp_path / uuid4().hex
        directory.mkdir()
        node, strategy, observer, task = await start(
            profile_for(native_catalog, redis_server), directory
        )
        try:
            await seed(node, strategy)
            strategy.pause()
            if kind in {"loss", "drawdown"}:
                strategy.guard.state = {
                    "day": pd.Timestamp.now(tz="UTC").date().isoformat(),
                    "daily_start": 100 if kind == "loss" else 50,
                    "peak": 50 if kind == "loss" else 100,
                }
            if kind == "source":
                strategy.guard.profile["strategy_hash"] = "changed"
            if kind == "disconnected":
                strategy.guard.reconciled = False
            if kind == "storage":
                strategy.guard.healthy = lambda: False
            with pytest.raises(ValueError):
                strategy.activate()
            assert not strategy.active and not node.cache.orders()
        finally:
            await stop(node, strategy, task)

    asyncio.run(scenario())


def test_unknown_native_order_blocks_restart_without_resubmission(
    native_catalog, redis_server, tmp_path
):
    async def scenario():
        from nautilus_trader.model.enums import OrderSide

        directory = tmp_path / uuid4().hex
        directory.mkdir()
        profile = profile_for(native_catalog, redis_server)
        node, strategy, observer, task = await start(profile, directory)
        try:
            await seed(node, strategy)
            order = strategy.order_factory.market(
                strategy.instrument.id, OrderSide.BUY, Quantity(0.001, 8)
            )
            node.kernel.cache.add_order(
                order
            )  # unknown/initialized durable intent, never submitted
            assert not strategy.guard.ready(strategy)
        finally:
            await stop(node, strategy, task)
        with pytest.raises(ValueError, match="Interrupted"):
            build_node(
                profile, directory, asyncio.get_running_loop(), data_factory=FeedFactory
            )

    asyncio.run(scenario())


def test_unclean_restart_blocks_before_connecting(
    native_catalog, redis_server, tmp_path
):
    from trading.runtime import worker

    directory = tmp_path / uuid4().hex
    directory.mkdir()
    directory.joinpath("unclean").touch()
    with pytest.raises(ValueError, match="Unclean"):
        asyncio.run(
            worker(
                profile_for(native_catalog, redis_server),
                directory,
                data_factory=FeedFactory,
            )
        )
    status = json.loads(directory.joinpath("status.json").read_text())
    assert status["status"] == "blocked"
    assert directory.joinpath("unclean").exists()


def test_live_native_cache_cannot_be_reused_with_another_key(
    native_catalog, redis_server, tmp_path, monkeypatch
):
    from trading.runtime import KrakenLiveExecClientFactory
    from unittest.mock import Mock

    directory = tmp_path / uuid4().hex
    directory.mkdir()
    profile = profile_for(native_catalog, redis_server)
    profile["mode"] = "live"
    monkeypatch.setenv("KRAKEN_LIVE_API_KEY", "FAKE_KEY_ONE")
    monkeypatch.setenv("KRAKEN_LIVE_API_SECRET", "ZmFrZQ==")
    constructor = Mock(side_effect=RuntimeError("NO REAL CLIENT CONSTRUCTION"))
    monkeypatch.setattr(KrakenLiveExecClientFactory, "create", constructor)

    async def scenario():
        with pytest.raises(RuntimeError, match="NO REAL"):
            build_node(
                profile, directory, asyncio.get_running_loop(), data_factory=FeedFactory
            )
        monkeypatch.setenv("KRAKEN_LIVE_API_KEY", "FAKE_KEY_TWO")
        with pytest.raises(ValueError, match="another API key"):
            build_node(
                profile, directory, asyncio.get_running_loop(), data_factory=FeedFactory
            )
        assert constructor.call_count == 1

    asyncio.run(scenario())
