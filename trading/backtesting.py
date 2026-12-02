"""Native BacktestNode is the primary runner, including advanced native configs."""

from .storage import ConfigurationError
from pathlib import Path
import json
import hashlib
from time import perf_counter
from uuid import uuid4

import msgspec
from strategies import get_strategies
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

from .backtest_fees import FEE_CONFIG_PATH, recorded_spot_fees
from .data import CATALOG, catalog, get_instrument, bar_type
from .reporting import Observations, ObservationConfig, report_payload, overview
from .storage import ROOT, atomic_json


class CurrentInstrumentCatalog(ParquetDataCatalog):
    """One current definition per id; preserve all historical data and snapshots.

    Native Node otherwise loads every definition, and an older one can replace
    the latest rates. This is snapshot selection, not an execution model.
    """

    def __init__(self, *args, fee_rates=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fee_rates = fee_rates or {}

    def query(self, *args, **kwargs):
        from nautilus_trader.model.data import Bar
        import pandas as pd

        if kwargs.get("data_cls") is not Bar:
            return super().query(*args, **kwargs)
        # Catalog range predicates use ts_init. Read the selected bar streams
        # before applying the historical close bounds, otherwise REST reception
        # times can exclude valid earlier candles before normalization.
        start, end = kwargs.get("start"), kwargs.get("end")
        values = super().query(*args, **{**kwargs, "start": None, "end": None})
        left = pd.Timestamp(start).value if start is not None else None
        right = pd.Timestamp(end).value if end is not None else None
        return [
            Bar(
                b.bar_type,
                b.open,
                b.high,
                b.low,
                b.close,
                b.volume,
                b.ts_event,
                b.ts_event,
            )
            if b.ts_init != b.ts_event
            else b
            for b in values
            if (left is None or b.ts_event >= left)
            and (right is None or b.ts_event <= right)
        ]

    def instruments(self, *args, **kwargs):
        latest = {}
        for item in super().instruments(*args, **kwargs):
            key = str(item.id)
            if key not in latest or item.ts_init > latest[key].ts_init:
                latest[key] = item
        for key in latest.keys() & self.fee_rates.keys():
            item = latest[key]
            definition = type(item).to_dict(item)
            maker, taker = self.fee_rates[key]
            definition.update(maker_fee=maker, taker_fee=taker)
            latest[key] = type(item).from_dict(definition)
        return list(latest.values())


class CatalogNode(BacktestNode):
    # A per-run subclass binds rates for both the engine build and eager
    # classmethod catalog loader, without shared mutable state.
    fee_rates = None

    @classmethod
    def load_catalog(cls, config):
        return CurrentInstrumentCatalog(
            path=config.catalog_path,
            fs_protocol=config.catalog_fs_protocol,
            fs_storage_options=config.catalog_fs_storage_options,
            fs_rust_storage_options=config.catalog_fs_rust_storage_options,
            fee_rates=cls.fee_rates,
        )

    @classmethod
    def for_run(cls, config):
        rates = {}
        for venue in config.venues:
            model = venue.fee_model
            if model and model.config_path == FEE_CONFIG_PATH:
                spec = model.config
                rates[spec["instrument_id"]] = (spec["maker_fee"], spec["taker_fee"])
        return type("PricedCatalogNode", (cls,), {"fee_rates": rates}) if rates else cls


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
                else recorded_spot_fees(instrument)
                if venue == "KRAKEN"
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


def execute(config, output=None, tearsheet=True, allow_gaps=False):
    if not isinstance(allow_gaps, bool):
        raise ConfigurationError("allow_gaps must be an explicit boolean.")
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
    output = Path(output) if output else ROOT / "experiments" / uuid4().hex
    output.mkdir(parents=True, exist_ok=False)
    serialized_config = json.loads(config.json())
    atomic_json(output / "config.json", serialized_config)
    import os
    from datetime import datetime, timezone
    from .experiments import data_quality, performance, save_artifacts

    from . import NAUTILUS_VERSION

    code_hash = hashlib.sha256()
    for source in sorted(Path(__file__).parent.glob("*.py")):
        code_hash.update(source.name.encode() + source.read_bytes())
    provenance = {
        "nautilus_version": NAUTILUS_VERSION,
        "owner_pid": os.getpid(),
        "integration_sha256": code_hash.hexdigest(),
    }
    created_at = datetime.now(timezone.utc).isoformat()
    atomic_json(
        output / "overview.json",
        {
            "id": output.name,
            "status": "running",
            "created_at": created_at,
            **provenance,
            "config": serialized_config,
            "duration_seconds": 0,
        },
    )
    node = None
    quality = None
    started = perf_counter()
    try:
        validate_run(config)
        quality = data_quality(config, allow_gaps)
        atomic_json(output / "data_quality.json", quality)
        if quality["status"] == "blocked":
            raise ConfigurationError(
                "Historical dataset incomplete or invalid; inspect data_quality.json. Explicit allow_gaps is required for gaps."
            )
        node = CatalogNode.for_run(config)([config])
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
        initial_equity = None
        if len(config.venues) == 1:
            funding = [v.split() for v in config.venues[0].starting_balances]
            currency = funding[0][-1]
            if all(parts[-1] == currency or float(parts[0]) == 0 for parts in funding):
                initial_equity = sum(
                    float(parts[0]) for parts in funding if parts[-1] == currency
                )
        result = {
            "id": output.name,
            "status": "completed",
            "created_at": created_at,
            **provenance,
            "data_quality": quality,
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
            **report_payload(engine, observer, output, tearsheet, initial_equity),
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
        result["metrics"] = performance(result)
        save_artifacts(result, output)
        atomic_json(output / "result.json", result)
        atomic_json(output / "overview.json", overview(result))
        return result
    except Exception as error:
        # No raw framework exceptions in API responses: native configs may later contain sensitive fields.
        failure = {
            "id": output.name,
            "status": "failed",
            "created_at": created_at,
            **provenance,
            "data_quality": quality,
            "strategies": [
                {
                    "name": s.config.get("strategy_name", s.strategy_path),
                    "parameters": s.config.get("parameters", {}),
                    "source_hash": get_strategies()
                    .get(s.config.get("strategy_name"), {})
                    .get("source_hash"),
                }
                for s in (config.engine.strategies or [])
            ],
            "engine": "nautilus_trader",
            "config": serialized_config,
            "duration_seconds": perf_counter() - started,
            "error": {
                "type": type(error).__name__,
                "message": str(error)
                if isinstance(error, ConfigurationError)
                else "Native backtest failed; inspect configuration, period and local data.",
            },
        }
        save_artifacts(failure, output)
        atomic_json(output / "error.json", failure)
        atomic_json(output / "overview.json", failure)
        raise
    finally:
        if node:
            node.dispose()
