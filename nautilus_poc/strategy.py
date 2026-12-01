"""Portage MA : signaux existants, ordres et comptes gérés par Nautilus."""
from collections import deque
from decimal import Decimal, ROUND_DOWN

import pandas as pd
from nautilus_trader.model.currencies import BTC, EUR
from nautilus_trader.model.enums import OrderSide, TimeInForce
from nautilus_trader.model.identifiers import Venue
from nautilus_trader.model.objects import Quantity
from nautilus_trader.trading.strategy import Strategy

from backtest.engine import order_rejection
from strategies.moving_average import strategy as moving_average


class MovingAveragePOC(Strategy):
    def __init__(self, instrument, bar_type, frame, config, rules):
        super().__init__()
        self.instrument, self.bar_type = instrument, bar_type
        self.settings, self.rules = config, rules
        self.last_open = int(frame.timestamp.iloc[-1].value)
        self.closes = deque(maxlen=config['long_window'])
        self.pending_signal = 0
        self.trades, self.rejections = [], []
        self.curve = [{'timestamp':frame.timestamp.iloc[0].isoformat(),'equity':config['capital']}]
        self.bar_count = 0

    def on_start(self):
        self.subscribe_bars(self.bar_type)
        self.subscribe_quote_ticks(self.instrument.id)

    def on_bar(self, bar):
        self.closes.append(bar.close.as_double())
        self.pending_signal = moving_average(pd.DataFrame({'close':list(self.closes)}), self.settings['short_window'], self.settings['long_window'])
        self.bar_count += 1
        if self.bar_count > 1:
            account = self.cache.account_for_venue(Venue('KRAKEN'))
            equity = account.balance_total(EUR).as_double() + account.balance_total(BTC).as_double()*bar.close.as_double()
            self.curve.append({'timestamp':(pd.Timestamp(bar.ts_event,unit='ns',tz='UTC')-pd.Timedelta(minutes=5)).isoformat(),'equity':equity})

    def on_quote_tick(self, tick):
        if tick.ts_event > self.last_open:
            return  # Mark final : aucune liquidation ou opération supplémentaire.
        account = self.cache.account_for_venue(Venue('KRAKEN'))
        cash, held = account.balance_total(EUR).as_double(), account.balance_total(BTC).as_double()
        buy = self.pending_signal == 1 and held == 0
        sell = self.pending_signal == -1 and held > 0
        if not buy and not sell:
            return
        price = tick.ask_price.as_double() if buy else tick.bid_price.as_double()
        quantity = cash*self.settings['position_size']/(price*(1+self.settings['fee_rate'])) if buy else held
        quantity = float(Decimal(str(quantity)).quantize(Decimal(1).scaleb(-self.rules['lot_decimals']),rounding=ROUND_DOWN))
        reason = order_rejection(quantity,price,self.rules)
        if quantity <= 0 or reason:
            # Garde exacte du notional avant l'arrondi monétaire EUR natif au centime.
            self.rejections.append({'timestamp':pd.Timestamp(tick.ts_event,unit='ns',tz='UTC').isoformat(), 'reason':reason or 'Quantité nulle'})
            return
        order = self.order_factory.market(self.instrument.id, OrderSide.BUY if buy else OrderSide.SELL,
            Quantity(Decimal(str(quantity)),self.instrument.size_precision), time_in_force=TimeInForce.IOC)
        self.submit_order(order)

    def on_order_filled(self, event):
        if str(event.commission.currency) != 'EUR':
            raise RuntimeError('Commission non EUR hors périmètre du POC.')
        self.trades.append({'timestamp':pd.Timestamp(event.ts_event,unit='ns',tz='UTC').isoformat(),
            'side':'BUY' if event.order_side == OrderSide.BUY else 'SELL',
            'price':event.last_px.as_double(),'quantity':event.last_qty.as_double(),'fee':event.commission.as_double()})

    def on_order_denied(self, event):
        self.rejections.append({'timestamp':pd.Timestamp(event.ts_event,unit='ns',tz='UTC').isoformat(),'reason':event.reason})

    def on_order_rejected(self, event):
        self.rejections.append({'timestamp':pd.Timestamp(event.ts_event,unit='ns',tz='UTC').isoformat(),'reason':event.reason})
