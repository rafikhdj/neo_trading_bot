"""Native BacktestNode is the primary runner, including advanced native configs."""

from .storage import ConfigurationError
from pathlib import Path
import json
import hashlib
from time import perf_counter
from uuid import uuid4

import msgspec
from nautilus_trader.backtest.config import (
    BacktestRunConfig,
    BacktestVenueConfig,
    BacktestDataConfig,
    BacktestEngineConfig,
)
from nautilus_trader.backtest.config import (
    ImportableFillModelConfig,
    ImportableFeeModelConfig,
)
from nautilus_trader.backtest.node import BacktestNode
from nautilus_trader.config import ImportableStrategyConfig, LoggingConfig
from nautilus_trader.persistence.catalog import ParquetDataCatalog

from .data import CATALOG, catalog, get_instrument, bar_type
from .reporting import Observations, ObservationConfig, report_payload, overview
from .storage import ROOT, atomic_json


class CurrentInstrumentCatalog(ParquetDataCatalog):
    """One current definition per id; preserve all historical data and snapshots.

    Native Node otherwise loads every definition, and an older one can replace
    the latest rates. This is snapshot selection, not an execution model.
    """

    def instruments(self, *args, **kwargs):
        latest = {}
        for item in super().instruments(*args, **kwargs):
            key = str(item.id)
            if key not in latest or item.ts_init > latest[key].ts_init:
                latest[key] = item
        return list(latest.values())


class CatalogNode(BacktestNode):
    @classmethod
    def load_catalog(cls, config):
        return CurrentInstrumentCatalog(
            path=config.catalog_path,
            fs_protocol=config.catalog_fs_protocol,
            fs_storage_options=config.catalog_fs_storage_options,
            fs_rust_storage_options=config.catalog_fs_rust_storage_options,
        )


def strategy_config(
    name, instrument_id, minutes=5, parameters=None, position_size=0.1, tag="001"
):
    return ImportableStrategyConfig(
        strategy_path="trading.strategy:SignalStrategy",
        config_path="trading.strategy:SignalConfig",
        config={
            "strategy_name": name,
            "bar_type": str(bar_type(instrument_id, minutes)),
            "parameters": parameters or {},
            "position_size": position_size,
            "order_id_tag": tag,
            "use_uuid_client_order_ids": True,
        },
    )


def research_config(
    name,
    instrument_id,
    minutes=5,
    parameters=None,
    capital=50.0,
    position_size=0.1,
    start=None,
    end=None,
    path=CATALOG,
    account_type="CASH",
    leverage=1.0,
    slippage_probability=0.0,
    commission=None,
):
    instrument = get_instrument(instrument_id, path)
    from nautilus_trader.model.instruments import CurrencyPair

    if not isinstance(instrument, CurrencyPair):
        raise ConfigurationError(
            "The twelve signal adapters retain spot-pair sizing. Use an appropriate native Strategy for contracts/equities."
        )
    if not 0 < capital <= 1e9:
        raise ConfigurationError("Invalid capital.")
    venue = str(instrument.id.venue)
    return BacktestRunConfig(
        venues=[
            BacktestVenueConfig(
                name=venue,
                oms_type="NETTING",
                account_type=account_type,
                starting_balances=[f"{capital} {instrument.quote_currency}"],
                default_leverage=leverage,
                base_currency=str(instrument.quote_currency)
                if account_type == "MARGIN"
                else None,
                liquidation_enabled=account_type == "MARGIN",
                allow_cash_borrowing=False,
                liquidity_consumption=True,
                fill_model=ImportableFillModelConfig(
                    fill_model_path="nautilus_trader.backtest.models:FillModel",
                    config_path="nautilus_trader.backtest.config:FillModelConfig",
                    config={"prob_slippage": slippage_probability, "random_seed": 42},
                ),
                fee_model=ImportableFeeModelConfig(
                    fee_model_path="nautilus_trader.backtest.models:FixedFeeModel",
                    config_path="nautilus_trader.backtest.config:FixedFeeModelConfig",
                    config={"commission": commission, "charge_commission_once": False},
                )
                if commission
                else None,
            )
        ],
        data=[
            BacktestDataConfig(
                catalog_path=str(Path(path).resolve()),
                data_cls="nautilus_trader.model.data:Bar",
                instrument_id=instrument.id,
                bar_spec=f"{minutes}-MINUTE-LAST",
                start_time=start,
                end_time=end,
            )
        ],
        engine=BacktestEngineConfig(
            logging=LoggingConfig(bypass_logging=True),
            strategies=[
                strategy_config(name, instrument_id, minutes, parameters, position_size)
            ],
        ),
        raise_exception=True,
        dispose_on_completion=False,
        start=start,
        end=end,
    )


def validate_run(config):
    if config.data_clients:
        raise ConfigurationError(
            "Backtests must be offline: import data before running."
        )
    if config.engine and config.engine.risk_engine and config.engine.risk_engine.bypass:
        raise ConfigurationError("Native risk bypass is forbidden.")
    for venue in config.venues:
        if venue.allow_cash_borrowing:
            raise ConfigurationError(
                "Cash borrowing is forbidden; select a verified margin market."
            )
        account = str(venue.account_type).split(".")[-1]
        if account == "CASH" and (venue.default_leverage != 1 or venue.leverages):
            raise ConfigurationError("Leverage requires a margin account.")
        if venue.name == "KRAKEN" and account == "MARGIN":
            for dataset in config.data:
                ids = (
                    [dataset.instrument_id]
                    if dataset.instrument_id
                    else dataset.instrument_ids or []
                )
                if not ids:
                    raise ConfigurationError(
                        "Explicit instruments are required for Kraken margin."
                    )
                for key in ids:
                    instrument = get_instrument(str(key), dataset.catalog_path)
                    info = instrument.info or {}
                    allowed = set(info.get("leverage_buy", [])) & set(
                        info.get("leverage_sell", [])
                    )
                    leverage = (venue.leverages or {}).get(
                        str(key), venue.default_leverage
                    )
                    if not allowed or leverage not in allowed:
                        raise ConfigurationError(
                            "Kraken margin/leverage not verified for this instrument."
                        )
                    if not instrument.margin_init or not instrument.margin_maint:
                        raise ConfigurationError(
                            "Kraken provider does not supply margin rates; validated native instrument margin rates required."
                        )
                    if not venue.liquidation_enabled:
                        raise ConfigurationError(
                            "Kraken margin simulation requires native liquidation enabled."
                        )


def execute(config, output=None, tearsheet=True):
    if isinstance(config, dict):
        config = BacktestRunConfig.parse(msgspec.json.encode(config))
    config = msgspec.structs.replace(
        config, dispose_on_completion=False, raise_exception=True
    )
    # Native 1.231 CASH risk skips an unknown base balance. Explicit zero
    # balances let the native check reject unfunded sells, without enabling borrowing.
    definitions = {}
    for data in config.data:
        for instrument in catalog(data.catalog_path).instruments():
            definitions[str(instrument.id)] = instrument
    venues = []
    for venue in config.venues:
        balances = list(venue.starting_balances)
        currencies = {v.split()[-1] for v in balances}
        if str(venue.account_type).split(".")[-1] == "CASH":
            for instrument in definitions.values():
                if str(instrument.id.venue) == venue.name and hasattr(
                    instrument, "base_currency"
                ):
                    code = str(instrument.base_currency)
                    if code not in currencies:
                        balances.append(f"0 {code}")
                        currencies.add(code)
        venues.append(msgspec.structs.replace(venue, starting_balances=balances))
    config = msgspec.structs.replace(config, venues=venues)
    validate_run(config)
    output = Path(output) if output else ROOT / "experiments" / uuid4().hex
    output.mkdir(parents=True, exist_ok=False)
    serialized_config = json.loads(config.json())
    atomic_json(output / "config.json", serialized_config)
    node = None
    started = perf_counter()
    try:
        node = CatalogNode([config])
        node.build()
        engine = node.get_engine(config.id)
        # A read-only observation actor supplies chart samples from native balances.
        kinds = []
        for dataset in config.data:
            if dataset.bar_types:
                kinds.extend(dataset.bar_types)
            elif dataset.instrument_id and dataset.bar_spec:
                kinds.append(f"{dataset.instrument_id}-{dataset.bar_spec}-EXTERNAL")
        observer = None
        if kinds and len(config.venues) == 1:
            venue = config.venues[0]
            currency = venue.starting_balances[0].split()[-1]
            observer = Observations(
                ObservationConfig(
                    bar_types=list(dict.fromkeys(kinds)),
                    venue=venue.name,
                    currency=currency,
                )
            )
            engine.add_actor(observer)
        results = node.run()
        if not results or not results[0].iterations:
            raise RuntimeError("Native run returned no result.")
        if any(strategy.is_faulted for strategy in engine.trader.strategies()):
            raise RuntimeError("A native strategy faulted during execution.")
        result = {
            "id": output.name,
            "status": "completed",
            "engine": "nautilus_trader",
            "config": serialized_config,
            "duration_seconds": perf_counter() - started,
            "period": {
                "requested_start": config.start,
                "requested_end": config.end,
                "first_event_ns": results[0].backtest_start,
                "last_event_ns": results[0].backtest_end,
                "native_event_count": results[0].iterations,
            },
            **report_payload(engine, observer, output, tearsheet),
        }
        result["signals"] = {
            str(s.id): getattr(s, "signals", []) for s in engine.trader.strategies()
        }
        result["strategies"] = [
            {
                "id": str(s.id),
                "name": getattr(s.config, "strategy_name", type(s).__name__),
                "parameters": getattr(s.config, "parameters", {}),
                "source_hash": getattr(s, "spec", {}).get("source_hash"),
            }
            for s in engine.trader.strategies()
        ]
        result["instruments"] = [type(i).to_dict(i) for i in engine.cache.instruments()]
        result["native_bar_sha256"] = (
            hashlib.sha256(
                json.dumps(observer.bars, sort_keys=True).encode()
            ).hexdigest()
            if observer
            else None
        )
        from . import NAUTILUS_VERSION

        result["nautilus_version"] = NAUTILUS_VERSION
        result["duration_seconds"] = perf_counter() - started
        result["limitations"] = [
            "Instrument definitions are snapshots, not historical point-in-time rules.",
            "Native margin uses the recorded model; Kraken discretionary liquidation, borrow/rollover charges and collateral haircuts are not replicated automatically.",
            "Marked-equity charts require valuation in one quote currency; no invented FX conversion.",
            "OHLCV simulation is not an observed order book; tick/L2/L3 liquidity requires corresponding catalog data and native venue configuration.",
        ]
        atomic_json(output / "result.json", result)
        atomic_json(output / "overview.json", overview(result))
        return result
    except Exception as error:
        # No raw framework exceptions in API responses: native configs may later contain sensitive fields.
        failure = {
            "id": output.name,
            "status": "error",
            "engine": "nautilus_trader",
            "config": serialized_config,
            "duration_seconds": perf_counter() - started,
            "error": {
                "type": type(error).__name__,
                "message": "Native backtest failed; inspect configuration, period and local data.",
            },
        }
        atomic_json(output / "error.json", failure)
        atomic_json(output / "overview.json", failure)
        raise
    finally:
        if node:
            node.dispose()
