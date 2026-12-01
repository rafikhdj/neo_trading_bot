"""Native TradingNode: Kraken public feed + native sandbox, or disabled Kraken live."""

from .storage import ConfigurationError
import asyncio
import hashlib
import json
import os
from pathlib import Path
import signal

import msgspec
import pandas as pd
import redis
from nautilus_trader.adapters.kraken.config import (
    KrakenDataClientConfig,
    KrakenExecClientConfig,
)
from nautilus_trader.adapters.kraken.factories import (
    KrakenLiveDataClientFactory,
    KrakenLiveExecClientFactory,
)
from nautilus_trader.adapters.sandbox.config import SandboxExecutionClientConfig
from nautilus_trader.adapters.sandbox.factory import (
    SandboxLiveExecClientFactory as NativeSandboxFactory,
)
from nautilus_trader.config import (
    TradingNodeConfig,
    CacheConfig,
    DatabaseConfig,
    InstrumentProviderConfig,
    LiveExecEngineConfig,
    LiveRiskEngineConfig,
    LiveDataEngineConfig,
    LoggingConfig,
    StreamingConfig,
)
from nautilus_trader.live.node import TradingNode
from nautilus_trader.model.enums import TradingState
from nautilus_trader.model.identifiers import Venue

from .data import CATALOG, get_instrument, bar_type
from .reporting import native_reports, Observations, ObservationConfig
from .storage import ROOT, atomic_json, clean
from .strategy import SignalConfig, SignalStrategy


def redis_connection(port=6379):
    client = redis.Redis(
        host="127.0.0.1", port=port, socket_timeout=1, socket_connect_timeout=1
    )
    client.ping()
    settings = client.config_get("append*")
    settings = {
        (k.decode() if isinstance(k, bytes) else k): (
            v.decode() if isinstance(v, bytes) else v
        )
        for k, v in settings.items()
    }
    if settings.get("appendonly") != "yes" or settings.get("appendfsync") != "always":
        raise ConfigurationError(
            "Native cache requires local Redis with appendonly yes and appendfsync always."
        )
    client.set(
        "neo-health", b"1", ex=5
    )  # detect write errors (disk full/read-only/OOM), not only PING
    return client


class SandboxLiveExecClientFactory(NativeSandboxFactory):
    """Use native persisted balances; never reset an existing simulated wallet.

    Sandbox 1.231 initializes starting balances in its constructor. The only
    adaptation here feeds the loaded native totals back into that constructor.
    Interrupted open/inflight orders are blocked, never blindly resubmitted.
    """

    @staticmethod
    def create(loop, name, config, portfolio, msgbus, cache, clock):
        venue = Venue(config.venue)
        if any(not order.is_closed for order in cache.orders(venue=venue)):
            raise ConfigurationError(
                "Interrupted sandbox orders require explicit investigation; activation blocked."
            )
        account = cache.account_for_venue(venue)
        if account:
            if any(b.locked.as_double() != 0 for b in account.balances().values()):
                raise ConfigurationError(
                    "Reserved sandbox funds without recovered orders; activation blocked."
                )
            config = msgspec.structs.replace(
                config,
                starting_balances=[str(v) for v in account.balances_total().values()],
            )
        return NativeSandboxFactory.create(
            loop, name, config, portfolio, msgbus, cache, clock
        )


# The 1.231 node builder passes `portfolio` only for this exact class name.
# Preserve the expected native name while exposing a descriptive local alias.
RecoverableSandboxFactory = SandboxLiveExecClientFactory


def dispose_node(node):
    # asyncio.run owns our loop. TradingNode.dispose would stop that loop
    # globally; use its public kernel disposal after stop_async instead.
    node.kernel.dispose()
    if node.kernel.executor:
        node.kernel.executor.shutdown(wait=True, cancel_futures=True)


def archive_stream(node, profile, run_dir):
    from nautilus_trader.model.data import Bar, QuoteTick, TradeTick
    from .data import catalog

    source = catalog(Path(run_dir) / "stream")
    target = catalog(Path(run_dir) / "history")
    if not target.instruments():
        target.write_data(
            [get_instrument(profile["instrument_id"], profile.get("catalog", CATALOG))]
        )
    for data_type in (Bar, QuoteTick, TradeTick):
        # Native conversion also transforms INTERNAL bars to EXTERNAL stored bars.
        source.convert_stream_to_data(
            str(node.instance_id), data_type, other_catalog=target, subdirectory="live"
        )


class RiskGuard:
    """Only policies absent from native RiskEngine. Native cache is authoritative."""

    def __init__(self, node, profile, healthy=lambda: True):
        self.node, self.profile, self.healthy = node, profile, healthy
        self.reconciled = False
        self.state = {}
        self.fingerprint = hashlib.sha256(
            json.dumps(profile, sort_keys=True).encode()
        ).hexdigest()

    def ready(self, strategy):
        if not self.source_matches(strategy):
            return False
        if not self.reconciled or not strategy.is_running:
            return False
        if strategy.warming:
            return False
        if (
            not self.node.kernel.data_engine.check_connected()
            or not self.node.kernel.exec_engine.check_connected()
        ):
            return False
        if not self.node.kernel.exec_engine.check_integrity() or not self.healthy():
            return False
        if any(not order.is_closed for order in self.node.cache.orders()):
            return False
        if (
            not strategy.history
            or (self.node.kernel.clock.timestamp_ns() - strategy.last_bar) / 1e9
            > strategy.config.max_data_age_seconds
        ):
            return False
        quote = self.node.cache.quote_tick(strategy.kind.instrument_id)
        if quote is None or (
            self.node.kernel.clock.timestamp_ns() - quote.ts_init
        ) / 1e9 > min(60, strategy.config.max_data_age_seconds):
            return False
        if not 0 < quote.bid_price.as_double() <= quote.ask_price.as_double():
            return False
        account = self.node.cache.account_for_venue(strategy.instrument.id.venue)
        held = (
            account.balance_total(strategy.instrument.base_currency)
            if account
            else None
        )
        owned = sum(
            p.signed_qty
            for p in self.node.cache.positions_open(
                strategy_id=strategy.id, instrument_id=strategy.instrument.id
            )
        )
        if held and abs(held.as_double() - owned) > float(
            strategy.instrument.size_increment
        ):
            return False  # never silently adopt/liquidate an unrelated live wallet
        cached = self.node.cache.get("neo-profile")
        if cached and cached.decode() != self.fingerprint:
            return False
        if "changed" in (strategy.reason or "").lower():
            return False
        return not Path(strategy.config.kill_file).exists()

    def source_matches(self, strategy):
        try:
            path = Path(strategy.spec["function"].__globals__["__file__"])
            return (
                self.profile.get("strategy_hash")
                == strategy.spec["source_hash"]
                == hashlib.sha256(path.read_bytes()).hexdigest()
            )
        except (OSError, KeyError):
            return False

    def equity(self, strategy, mark):
        account = self.node.cache.account_for_venue(strategy.instrument.id.venue)
        quote, base = (
            strategy.instrument.quote_currency,
            strategy.instrument.base_currency,
        )
        cash = account.balance_total(quote)
        held = account.balance_total(base)
        if cash is None:
            raise ConfigurationError("Quote balance unavailable.")
        return cash.as_double() + (held.as_double() * mark if held else 0)

    def check(self, strategy, bar):
        try:
            if not self.ready(strategy):
                return False
            key = "neo-risk"
            if not self.state:
                saved = self.node.cache.get(key)
                self.state = json.loads(saved) if saved else {}
            now = pd.Timestamp.now(tz="UTC")
            quote = self.node.cache.quote_tick(strategy.instrument.id)
            mark = quote.bid_price.as_double()
            equity = self.equity(strategy, mark)
            if equity <= 0:
                return False
            if self.state.get("day") != now.date().isoformat():
                self.state.update(day=now.date().isoformat(), daily_start=equity)
            peak = max(self.state.get("peak", equity), equity)
            self.state["peak"] = peak
            self.node.cache.add(key, json.dumps(self.state).encode())
            self.node.cache.add("neo-profile", self.fingerprint.encode())
            if self.state["daily_start"] - equity >= strategy.config.max_daily_loss:
                return False
            if 1 - equity / peak >= strategy.config.max_drawdown:
                return False
            account = self.node.cache.account_for_venue(strategy.instrument.id.venue)
            held = account.balance_total(strategy.instrument.base_currency)
            if held and held.as_double() * mark > strategy.config.max_capital:
                return False
            return True
        except Exception:
            return False


def build_node(
    profile, run_dir, loop, data_factory=None, exec_factory=None, check_storage=True
):
    if profile.get("exchange", "KRAKEN") != "KRAKEN":
        raise ConfigurationError(
            "Only the native Kraken connector is currently integrated; IB is not connected."
        )
    if profile.get("mode") not in {"paper", "live"}:
        raise ConfigurationError("Mode must be paper or live.")
    instrument = get_instrument(
        profile["instrument_id"], profile.get("catalog", CATALOG)
    )
    if str(instrument.id.venue) != "KRAKEN":
        raise ConfigurationError("Kraken instrument required.")
    if instrument.min_notional is None:
        raise ConfigurationError(
            "Kraken minimum notional missing; refresh market metadata."
        )
    port = int(profile.get("redis_port", 6379))
    if check_storage:
        redis_connection(port)
    run_dir = Path(run_dir)
    native_data = KrakenDataClientConfig(
        api_key="",
        api_secret="",
        instrument_provider=InstrumentProviderConfig(
            load_ids=frozenset([instrument.id])
        ),
        max_retries=2,
        http_timeout_secs=20,
    )
    live = profile["mode"] == "live"
    if live:
        key, secret = (
            os.environ.get("KRAKEN_LIVE_API_KEY"),
            os.environ.get("KRAKEN_LIVE_API_SECRET"),
        )
        if not key or not secret:
            raise ConfigurationError(
                "Dedicated KRAKEN_LIVE_API_KEY/SECRET required; read-only keys are never reused."
            )
        execution = KrakenExecClientConfig(
            api_key=key,
            api_secret=secret,
            instrument_provider=InstrumentProviderConfig(
                load_ids=frozenset([instrument.id])
            ),
            spot_positions_quote_currency=str(instrument.quote_currency),
            use_spot_position_reports=True,
            max_retries=0,
            http_timeout_secs=20,
        )
    else:
        execution = SandboxExecutionClientConfig(
            venue="KRAKEN",
            account_type="CASH",
            oms_type="NETTING",
            starting_balances=[
                f"{profile.get('capital', 50)} {instrument.quote_currency}",
                f"0 {instrument.base_currency}",
            ],
            bar_execution=False,
            trade_execution=True,
            use_random_ids=True,
            support_contingent_orders=False,
        )
    config = TradingNodeConfig(
        trader_id=f"NEO-{run_dir.name}",
        cache=CacheConfig(
            database=DatabaseConfig(
                host="127.0.0.1",
                port=port,
                connection_timeout=2,
                response_timeout=2,
                number_of_retries=1,
            ),
            use_instance_id=False,
            flush_on_start=False,
            persist_account_events=True,
        ),
        load_state=False,
        save_state=True,
        logging=LoggingConfig(log_level="OFF"),
        data_clients={"KRAKEN": native_data},
        exec_clients={"KRAKEN": execution},
        data_engine=LiveDataEngineConfig(
            time_bars_interval_type="right-open",
            time_bars_timestamp_on_close=True,
            time_bars_skip_first_non_full_bar=True,
            time_bars_build_with_no_updates=False,
            validate_data_sequence=True,
        ),
        risk_engine=LiveRiskEngineConfig(
            max_notional_per_order={
                str(instrument.id): profile.get("max_order_notional", 100)
            },
            max_order_submit_rate="10/00:00:01",
            max_order_modify_rate="10/00:00:01",
        ),
        exec_engine=LiveExecEngineConfig(
            reconciliation=live,
            open_check_interval_secs=30 if live else None,
            reconciliation_instrument_ids=[instrument.id],
            filter_unclaimed_external_orders=True,
        ),
        streaming=StreamingConfig(
            catalog_path=str(run_dir / "stream"), flush_interval_ms=1000
        ),
        timeout_post_stop=0.1,
        timeout_shutdown=2.0,
        timeout_disconnection=3.0,
    )
    node = TradingNode(config, loop=loop)
    if live:
        identity = hashlib.sha256(key.encode()).hexdigest().encode()
        previous = node.cache.get("neo-live-key-identity")
        if previous is not None and previous != identity:
            dispose_node(node)
            raise ConfigurationError(
                "Live cache belongs to another API key; never reuse it across accounts/keys."
            )
        node.kernel.cache.add("neo-live-key-identity", identity)
    # Kernel loads native Redis cache before factories are built.
    if not node.cache.instrument(instrument.id):
        node.kernel.cache.add_instrument(instrument)
    strategy = SignalStrategy(
        SignalConfig(
            strategy_name=profile["strategy"],
            bar_type=str(
                bar_type(instrument.id, profile.get("minutes", 5), source="INTERNAL")
            ),
            parameters=profile.get("parameters", {}),
            position_size=profile.get("position_size", 0.1),
            real_time=True,
            enabled=False,
            use_uuid_client_order_ids=True,
            historical_bars_open_stamped=True,
            kill_file=str(run_dir / "kill"),
            minimum_notional=instrument.min_notional.as_double(),
            max_order_notional=profile.get("max_order_notional", 100),
            max_capital=profile.get("max_capital", 1000),
            max_daily_loss=profile.get("max_daily_loss", 25),
            max_drawdown=profile.get("max_drawdown", 0.2),
            max_data_age_seconds=profile.get("max_data_age_seconds", 900),
        )
    )
    node.trader.add_strategy(strategy)
    node.trader.load()
    health = (
        (lambda: bool(redis_connection(port).ping()))
        if check_storage
        else (lambda: True)
    )
    strategy.guard = RiskGuard(node, profile, health)
    observer = Observations(
        ObservationConfig(
            bar_types=[str(strategy.kind)],
            venue="KRAKEN",
            currency=str(instrument.quote_currency),
        )
    )
    node.trader.add_actor(observer)
    node.add_data_client_factory("KRAKEN", data_factory or KrakenLiveDataClientFactory)
    node.add_exec_client_factory(
        "KRAKEN",
        exec_factory
        or (KrakenLiveExecClientFactory if live else RecoverableSandboxFactory),
    )
    try:
        node.build()
    except Exception:
        dispose_node(node)
        raise
    return node, strategy, observer


async def worker(profile, run_dir, data_factory=None, check_storage=True):
    import fcntl

    run_dir = Path(run_dir)
    lock_path = (
        ROOT / "live.lock" if profile["mode"] == "live" else run_dir / "worker.lock"
    )
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        command = run_dir / "command.json"
        command.unlink(missing_ok=True)  # no stale activation after a restart
        atomic_json(
            run_dir / "status.json",
            {"status": "starting", "mode": profile["mode"], "pid": os.getpid()},
        )
        node = None
        failed = False
        unclean = run_dir / "unclean"
        try:
            if profile["mode"] == "paper" and unclean.exists():
                raise ConfigurationError(
                    "Unclean sandbox shutdown; inspect native cache before acknowledging recovery."
                )
            unclean.touch()
            node, strategy, observer = build_node(
                profile,
                run_dir,
                asyncio.get_running_loop(),
                data_factory=data_factory,
                check_storage=check_storage,
            )
            task = asyncio.create_task(node.run_async())
            began = asyncio.get_running_loop().time()
            stopping = asyncio.Event()
            for sig in (signal.SIGINT, signal.SIGTERM):
                asyncio.get_running_loop().add_signal_handler(sig, stopping.set)
            while not stopping.is_set() and not task.done():
                if not await asyncio.to_thread(strategy.guard.healthy):
                    raise ConfigurationError("Native persistent cache is unavailable.")
                if (
                    not strategy.guard.source_matches(strategy)
                    and strategy.reason
                    != "Strategy source changed; revalidation required"
                ):
                    strategy.pause("Strategy source changed; revalidation required")
                    strategy.guard.reconciled = False
                if (
                    not strategy.is_running
                    and asyncio.get_running_loop().time() - began > 60
                ):
                    raise RuntimeError("Native startup did not complete.")
                connected = (
                    node.kernel.data_engine.check_connected()
                    and node.kernel.exec_engine.check_connected()
                )
                if not connected and strategy.active:
                    strategy.pause("Disconnected; reconcile and activate manually")
                    strategy.guard.reconciled = False
                if command.exists():
                    request = json.loads(command.read_text())
                    command.unlink()
                    action = request.get("action")
                    if action == "stop":
                        stopping.set()
                    elif action == "pause":
                        strategy.pause()
                    elif action == "activate":
                        if (
                            profile["mode"] == "live"
                            and request.get("confirmation")
                            != f"ENABLE LIVE {run_dir.name}"
                        ):
                            strategy.pause("Explicit live confirmation missing")
                        else:
                            strategy.guard.reconciled = bool(
                                connected
                                and (
                                    await node.kernel.exec_engine.reconcile_execution_state()
                                    if profile["mode"] == "live"
                                    else node.kernel.exec_engine.check_integrity()
                                )
                            )
                            try:
                                strategy.activate()
                                node.kernel.risk_engine.set_trading_state(
                                    TradingState.ACTIVE
                                )
                            except ValueError:
                                strategy.pause(
                                    "Activation blocked: inspect reconciliation, source hash, kill switch and risk checks"
                                )
                if (run_dir / "kill").exists():
                    strategy.pause("Kill switch; no liquidation")
                    node.kernel.risk_engine.set_trading_state(TradingState.HALTED)
                # Save native strategy metadata, account/order/position events are native cache writes.
                marker = (strategy.last_bar, strategy.active, strategy.reason)
                if marker != locals().get("saved_marker"):
                    node.trader.save()
                    saved_marker = marker
                frames = native_reports(node.kernel)
                snapshot = {
                    "status": "running"
                    if strategy.active
                    else "paused"
                    if strategy.is_running
                    else "starting",
                    "reason": strategy.reason,
                    "mode": profile["mode"],
                    "engine": "nautilus_trader",
                    "pid": os.getpid(),
                    "updated_at": pd.Timestamp.now(tz="UTC").isoformat(),
                    "connected": bool(connected),
                    "reconciled": strategy.guard.reconciled,
                    "warmup_bars": len(strategy.history),
                    "warming": strategy.warming,
                    "has_live_bar": node.cache.bar(strategy.kind) is not None,
                    "previous_incident": json.loads(
                        node.cache.get("neo-incident") or b"null"
                    ),
                    "reports": {
                        k: clean(v.reset_index().to_dict(orient="records"))
                        for k, v in frames.items()
                    },
                    "equity_curve": observer.equity[-2000:],
                    "bars": observer.bars[-2000:],
                }
                atomic_json(run_dir / "status.json", snapshot)
                await asyncio.sleep(0.5)
        except Exception as error:
            failed = True
            if node:
                node.kernel.cache.add(
                    "neo-incident",
                    json.dumps(
                        {
                            "reason": "Native runtime failed",
                            "error_type": type(error).__name__,
                            "timestamp": pd.Timestamp.now(tz="UTC").isoformat(),
                        }
                    ).encode(),
                )
            atomic_json(
                run_dir / "status.json",
                {
                    "status": "blocked",
                    "mode": profile["mode"],
                    "updated_at": pd.Timestamp.now(tz="UTC").isoformat(),
                    "error_type": type(error).__name__,
                    "reason": "Native runtime blocked; check Redis persistence, configuration and reconciliation. No automatic activation.",
                },
            )
            raise
        finally:
            if node:
                for strategy in node.trader.strategies():
                    strategy.pause("Stopped")
                await node.stop_async()
                if "task" in locals():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                dispose_node(node)
                try:
                    archive_stream(node, profile, run_dir)
                except Exception:
                    failed = True
                    atomic_json(
                        run_dir / "status.json",
                        {
                            "status": "blocked",
                            "mode": profile["mode"],
                            "reason": "Native stream archive incomplete; retain cache and inspect before restart.",
                        },
                    )
            if not failed:
                unclean.unlink(missing_ok=True)
                atomic_json(
                    run_dir / "status.json",
                    {
                        **locals().get("snapshot", {}),
                        "status": "stopped",
                        "mode": profile["mode"],
                        "connected": False,
                        "reconciled": False,
                        "updated_at": pd.Timestamp.now(tz="UTC").isoformat(),
                        "reason": "Native node stopped; no liquidation.",
                    },
                )
