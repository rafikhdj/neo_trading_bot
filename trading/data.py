"""Native Kraken HTTP client and ParquetDataCatalog. Public endpoints only."""

from .storage import ConfigurationError
import hashlib
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import numpy as np
import pandas as pd
import requests
from nautilus_trader.core import nautilus_pyo3 as pyo3
from nautilus_trader.model.data import Bar, BarType
from nautilus_trader.model.instruments import CurrencyPair, instruments_from_pyo3
from nautilus_trader.persistence.catalog import ParquetDataCatalog
from nautilus_trader.persistence.wranglers import BarDataWrangler

from .storage import ROOT, atomic_json

CATALOG = ROOT / "catalog"


def catalog(path=CATALOG):
    return ParquetDataCatalog(str(Path(path).resolve()))


def bar_type(instrument_id, minutes=5, source="EXTERNAL"):
    if type(minutes) is not int or minutes <= 0:
        raise ConfigurationError("Timeframe must be a positive number of minutes.")
    return BarType.from_str(f"{instrument_id}-{minutes}-MINUTE-LAST-{source}")


def validate_frame(frame, minutes):
    columns = ["timestamp", "open", "high", "low", "close", "volume"]
    result = frame[columns].copy()
    result["timestamp"] = pd.to_datetime(result.timestamp, utc=True)
    if (
        result.empty
        or result.timestamp.isna().any()
        or result.timestamp.duplicated().any()
        or not result.timestamp.is_monotonic_increasing
    ):
        raise ConfigurationError("Empty, unordered or duplicate historical data.")
    step = pd.Timedelta(minutes=minutes)
    if not ((result.timestamp.astype("int64") % step.value) == 0).all():
        raise ConfigurationError("Timestamps do not align with the requested interval.")
    result[columns[1:]] = result[columns[1:]].astype("float64")
    numbers = result[columns[1:]].to_numpy()
    if (
        not np.isfinite(numbers).all()
        or (numbers[:, :4] <= 0).any()
        or (numbers[:, 4] < 0).any()
    ):
        raise ConfigurationError("Invalid OHLCV values.")
    if (
        (result.high < result[["open", "low", "close"]].max(axis=1))
        | (result.low > result[["open", "high", "close"]].min(axis=1))
    ).any():
        raise ConfigurationError("Invalid OHLC bounds.")
    if (result.timestamp.iloc[-1] + step) > pd.Timestamp.now(tz="UTC"):
        raise ConfigurationError("History includes an unclosed candle.")
    return result


def bars_frame(bars, minutes):
    return pd.DataFrame(
        [
            {
                "timestamp": pd.Timestamp(b.ts_event, unit="ns", tz="UTC")
                - pd.Timedelta(minutes=minutes),
                "open": b.open.as_double(),
                "high": b.high.as_double(),
                "low": b.low.as_double(),
                "close": b.close.as_double(),
                "volume": b.volume.as_double(),
            }
            for b in bars
        ]
    )


async def instruments(path=CATALOG, client=None, market_metadata=None, pairs=None):
    # Explicit empty credentials prevent fallback to environment credentials.
    client = client or pyo3.KrakenSpotHttpClient(
        api_key="", api_secret="", timeout_secs=20
    )
    values = [
        i
        for i in instruments_from_pyo3(await client.request_instruments(pairs=pairs))
        if isinstance(i, CurrencyPair)
    ]
    # 1.231's provider omits costmin and margin tiers. Supplement only those
    # missing risk fields from Kraken's public AssetPairs, never private endpoints.
    if market_metadata is None:
        response = requests.get(
            "https://api.kraken.com/0/public/AssetPairs", timeout=20
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("error") or not isinstance(payload.get("result"), dict):
            raise ConfigurationError("Public Kraken market metadata unavailable.")
        market_metadata = payload["result"]
    enriched = []
    for instrument in values:
        metadata = market_metadata.get(str(instrument.raw_symbol), {})
        definition = CurrencyPair.to_dict(instrument)
        definition["info"] = {
            "leverage_buy": metadata.get("leverage_buy", []),
            "leverage_sell": metadata.get("leverage_sell", []),
            "rules_timestamp": pd.Timestamp.now(tz="UTC").isoformat(),
            "rules_source": "Kraken public AssetPairs",
            "status": metadata.get("status"),
        }
        if metadata.get("costmin"):
            definition["min_notional"] = (
                f"{metadata['costmin']} {instrument.quote_currency}"
            )
        # Native LeveragedMarginModel divides these rates by leverage. Use
        # Kraken's public margin-call level as a conservative simulator threshold,
        # never claim to reproduce discretionary venue liquidation between call/stop.
        call = metadata.get("margin_call")
        if (
            metadata.get("leverage_buy")
            and metadata.get("leverage_sell")
            and isinstance(call, (int, float))
            and 0 < call <= 100
        ):
            definition["margin_init"] = "1"
            definition["margin_maint"] = str(Decimal(str(call)) / 100)
            definition["info"]["margin_model"] = (
                "Conservative simulation: initial notional/leverage, maintenance at public margin_call; not Kraken liquidation replication."
            )
            definition["info"]["margin_call"] = call
            definition["info"]["margin_stop"] = metadata.get("margin_stop")
        enriched.append(CurrencyPair.from_dict(definition))
    values = enriched
    store = catalog(path)
    if values:
        store.write_data(values)
    return values


def get_instrument(instrument_id, path=CATALOG):
    found = catalog(path).instruments(instrument_ids=[str(instrument_id)])
    if not found:
        raise ConfigurationError(
            "Instrument absent from native catalog; run market-data instruments first."
        )
    return max(found, key=lambda i: i.ts_init)


def import_parquet(source, instrument_id, minutes=5, path=CATALOG):
    instrument = get_instrument(instrument_id, path)
    frame = validate_frame(pd.read_parquet(source), minutes)
    kind = bar_type(instrument_id, minutes)
    native = frame.set_index("timestamp").copy()
    native.index += pd.Timedelta(minutes=minutes)
    bars = BarDataWrangler(kind, instrument).process(native)
    store = catalog(path)
    prior = store.bars(bar_types=[str(kind)])
    if {b.ts_event for b in prior} & {b.ts_event for b in bars}:
        raise ConfigurationError(
            "Import overlaps existing candles; no silent overwrite."
        )
    store.write_data(bars)
    reloaded = [
        b
        for b in store.bars(bar_types=[str(kind)])
        if bars[0].ts_event <= b.ts_event <= bars[-1].ts_event
    ]
    if [Bar.to_dict(b) for b in reloaded] != [Bar.to_dict(b) for b in bars]:
        raise RuntimeError("Native catalog roundtrip integrity check failed.")
    restored = bars_frame(reloaded, minutes)
    errors = {
        key: float(np.max(np.abs(restored[key].to_numpy() - frame[key].to_numpy())))
        for key in ["open", "high", "low", "close", "volume"]
    }
    tolerance = {
        key: float(
            instrument.size_increment if key == "volume" else instrument.price_increment
        )
        / 2
        + 1e-8
        for key in errors
    }
    if any(errors[k] > tolerance[k] for k in errors):
        raise RuntimeError(
            "Instrument precision changed data beyond the documented rounding."
        )
    digest = hashlib.sha256(
        frame.to_json(date_format="iso", double_precision=15).encode()
    ).hexdigest()
    manifest = {
        "status": "verified",
        "instrument_id": str(instrument_id),
        "bar_type": str(kind),
        "rows": len(bars),
        "start": frame.timestamp.iloc[0],
        "end": frame.timestamp.iloc[-1] + pd.Timedelta(minutes=minutes),
        "source_sha256": hashlib.sha256(Path(source).read_bytes()).hexdigest(),
        "normalized_sha256": digest,
        "gaps": int(
            (frame.timestamp.diff().dropna() > pd.Timedelta(minutes=minutes)).sum()
        ),
        "quantization_max_error": errors,
        "rules_are_point_in_time": False,
    }
    atomic_json(Path(path).parent / "imports" / f"{uuid4().hex}.json", manifest)
    return manifest


async def fetch_bars(instrument_id, minutes, start, end, path=CATALOG, client=None):
    instrument = get_instrument(instrument_id, path)
    client = client or pyo3.KrakenSpotHttpClient(
        api_key="", api_secret="", timeout_secs=20
    )
    left, right = pd.Timestamp(start), pd.Timestamp(end)
    if left.tzinfo is None or right.tzinfo is None or left >= right:
        raise ConfigurationError("Explicit UTC historical bounds required.")
    kind = bar_type(instrument_id, minutes)
    for definition in await client.request_instruments(
        pairs=[str(instrument.raw_symbol)]
    ):
        client.cache_instrument(definition)
    values = await client.request_bars(
        pyo3.BarType.from_str(str(kind)),
        start=left.to_pydatetime(),
        end=right.to_pydatetime(),
        limit=720,
    )
    step_ns = pd.Timedelta(minutes=minutes).value
    bars = [
        Bar(
            b.bar_type,
            b.open,
            b.high,
            b.low,
            b.close,
            b.volume,
            b.ts_event + step_ns,
            max(b.ts_init, b.ts_event + step_ns),
        )
        for b in Bar.from_pyo3_list(values)
        if left.value <= b.ts_event
        and b.ts_event + step_ns <= min(right.value, pd.Timestamp.now(tz="UTC").value)
    ]
    # Kraken Spot OHLC is capped at the most recent 720 bars. Never claim older coverage.
    if not bars:
        raise ConfigurationError(
            "Kraken returned no closed candles for this period (recent 720-bar limit)."
        )
    frame = validate_frame(bars_frame(bars, minutes), minutes)
    prior = {b.ts_event for b in catalog(path).bars(bar_types=[str(kind)])}
    fresh = [b for b in bars if b.ts_event not in prior]
    if fresh:
        catalog(path).write_data(fresh)
    step = pd.Timedelta(minutes=minutes)
    complete = (
        frame.timestamp.iloc[0] <= left
        and frame.timestamp.iloc[-1] + step >= right
        and frame.timestamp.diff().dropna().eq(step).all()
    )
    return {
        "rows": len(bars),
        "new_rows": len(fresh),
        "complete": bool(complete),
        "requested_start": left,
        "requested_end": right,
        "actual_start": frame.timestamp.iloc[0],
        "actual_end": frame.timestamp.iloc[-1] + step,
        "limitation": "Kraken Spot OHLC: recent 720 bars only; use imported archives for older periods.",
    }
