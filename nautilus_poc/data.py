"""Parquet Kraken -> objets natifs Nautilus, sans réseau ni credentials."""
from decimal import Decimal
import hashlib
import json

import numpy as np
import pandas as pd

from nautilus_trader.model.currencies import BTC, EUR
from nautilus_trader.model.data import BarType, QuoteTick
from nautilus_trader.model.identifiers import InstrumentId, Symbol
from nautilus_trader.model.instruments import CurrencyPair
from nautilus_trader.model.objects import Money, Price, Quantity
from nautilus_trader.persistence.wranglers import BarDataWrangler

STEP = pd.Timedelta(minutes=5)


def timestamp(value):
    stamp = pd.Timestamp(value)
    if pd.isna(stamp):
        raise ValueError('Date invalide.')
    return stamp.tz_localize('UTC') if stamp.tzinfo is None else stamp.tz_convert('UTC')


def select_data(data, start=None, end=None):
    if data.empty:
        raise ValueError('Historique vide.')
    required = ['timestamp', 'open', 'high', 'low', 'close', 'volume']
    frame = data[required].copy()
    frame['timestamp'] = pd.to_datetime(frame.timestamp, utc=True)
    if frame.timestamp.isna().any() or frame.timestamp.duplicated().any() or not frame.timestamp.is_monotonic_increasing:
        raise ValueError('Timestamps invalides, dupliqués ou désordonnés.')
    left = timestamp(start) if start is not None else frame.timestamp.iloc[0]
    right = timestamp(end) if end is not None else frame.timestamp.iloc[-1] + STEP
    if left >= right:
        raise ValueError('Période invalide.')
    frame = frame[(frame.timestamp >= left) & (frame.timestamp + STEP <= right)
                  & (frame.timestamp + STEP <= pd.Timestamp.now(tz='UTC'))].reset_index(drop=True)
    if frame.empty:
        raise ValueError('Période sans bougie clôturée.')
    if not frame.timestamp.sub(pd.Timestamp('1970-01-01', tz='UTC')).mod(STEP).eq(pd.Timedelta(0)).all():
        raise ValueError('Bougies non alignées sur la grille 5 minutes UTC.')
    if not frame.timestamp.diff().dropna().eq(STEP).all():
        raise ValueError('Historique discontinu : sélectionner explicitement une période continue.')
    frame[required[1:]] = frame[required[1:]].apply(pd.to_numeric, errors='raise')
    values = frame[required[1:]].to_numpy(dtype=float)
    if not np.isfinite(values).all() or (values[:, :4] <= 0).any() or (values[:, 4] < 0).any():
        raise ValueError('OHLCV non fini ou négatif.')
    if ((frame.high < frame[['open','low','close']].max(axis=1)) | (frame.low > frame[['open','high','close']].min(axis=1))).any():
        raise ValueError('Bornes OHLC invalides.')
    return frame


def fingerprint(frame):
    payload = json.dumps([[row[0].isoformat(), *map(float, row[1:])] for row in frame.itertuples(index=False, name=None)], separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def instrument_for(rules, fee_rate):
    if rules.get('symbol', 'XBTEUR') != 'XBTEUR':
        raise ValueError('Snapshot attendu pour XBTEUR.')
    precision = rules['lot_decimals']
    if type(precision) is not int or not 0 <= precision <= 8:
        raise ValueError('POC BTC : précision de volume entre 0 et 8.')
    for key in ('ordermin', 'costmin'):
        value = Decimal(str(rules[key]))
        if not value.is_finite() or value < 0:
            raise ValueError('Minimum Kraken invalide.')
    return CurrencyPair(
        instrument_id=InstrumentId.from_str('BTC/EUR.KRAKEN'), raw_symbol=Symbol('XBTEUR'),
        base_currency=BTC, quote_currency=EUR, price_precision=8, size_precision=precision,
        price_increment=Price.from_str('0.00000001'), size_increment=Quantity(Decimal(1).scaleb(-precision), precision),
        ts_event=0, ts_init=0,
        min_quantity=Quantity(Decimal(str(rules['ordermin'])), precision) if Decimal(str(rules['ordermin'])) else None,
        min_notional=Money(Decimal(str(rules['costmin'])), EUR) if Decimal(str(rules['costmin'])) else None,
        maker_fee=Decimal(str(fee_rate)), taker_fee=Decimal(str(fee_rate)),
        info={'source':'local Kraken rules snapshot', 'price_precision_note':'synthetic quotes; not a verified Kraken tick size'})


def native_data(frame, instrument, slippage):
    bar_type = BarType.from_str('BTC/EUR.KRAKEN-5-MINUTE-LAST-EXTERNAL')
    closed = frame.set_index('timestamp').astype('float64').copy()
    closed.index += STEP  # Kraken timestamp = ouverture ; disponibilité native = clôture.
    bars = BarDataWrangler(bar_type, instrument).process(closed)
    size = Quantity(1_000_000, instrument.size_precision)
    quotes = []
    for row in frame.itertuples(index=False):
        ns = int(row.timestamp.value)
        quotes.append(QuoteTick(instrument.id, Price(row.open*(1-slippage), 8), Price(row.open*(1+slippage), 8), size, size, ns, ns))
    # Dernier mark pour le reporting natif, sans open suivant ni nouvel ordre.
    ns = int(closed.index[-1].value)
    close = float(frame.close.iloc[-1])
    quotes.append(QuoteTick(instrument.id, Price(close,8), Price(close,8), size,size,ns,ns))
    return bar_type, bars, quotes
