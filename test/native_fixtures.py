"""Synthetic inputs and native instrument definitions; no reference trading engine."""

from decimal import Decimal
import numpy as np
import pandas as pd
from nautilus_trader.model.currencies import BTC, EUR
from nautilus_trader.model.identifiers import InstrumentId, Symbol
from nautilus_trader.model.instruments import CurrencyPair
from nautilus_trader.model.objects import Money, Price, Quantity
from nautilus_trader.persistence.wranglers import BarDataWrangler
from trading.data import bar_type, validate_frame

RULES = {"symbol": "XBTEUR", "ordermin": "0.00006", "costmin": ".45", "lot_decimals": 8}


def instrument_for(rules=RULES, fee_rate=0.0025):
    return CurrencyPair(
        InstrumentId.from_str("BTC/EUR.KRAKEN"),
        Symbol("XBTEUR"),
        BTC,
        EUR,
        8,
        8,
        Price.from_str("0.00000001"),
        Quantity.from_str("0.00000001"),
        0,
        0,
        min_quantity=Quantity.from_str(rules["ordermin"]),
        min_notional=Money(Decimal(rules["costmin"]), EUR),
        maker_fee=Decimal(str(fee_rate)),
        taker_fee=Decimal(str(fee_rate)),
    )


def history(rising=False):
    prices = (
        np.arange(100, 200, dtype=float)
        if rising
        else np.r_[np.arange(100, 150), np.arange(150, 100, -1)].astype(float)
    )
    return pd.DataFrame(
        {
            "timestamp": pd.date_range(
                "2026-01-01", periods=100, freq="5min", tz="UTC"
            ),
            "open": prices,
            "high": prices + 1,
            "low": prices - 1,
            "close": prices,
            "volume": np.ones(100),
        }
    )


def select_data(frame):
    return validate_frame(frame, 5)


def native_data(frame, instrument, unused_slippage=0):
    kind = bar_type(instrument.id, 5)
    values = frame.set_index("timestamp").astype("float64").copy()
    values.index += pd.Timedelta(minutes=5)
    return kind, BarDataWrangler(kind, instrument).process(values), []
