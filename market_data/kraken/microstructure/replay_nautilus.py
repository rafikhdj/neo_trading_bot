#!/usr/bin/env python3
"""Prove pin-compatible native Nautilus objects can replay the audited JSONL stream."""
from collections import Counter
import calendar
from datetime import datetime
from decimal import Decimal
import argparse
import hashlib
import json
from pathlib import Path
import re

import nautilus_trader
from nautilus_trader.model.book import OrderBook
from nautilus_trader.model.data import BookOrder, OrderBookDelta, OrderBookDeltas, TradeTick
from nautilus_trader.model.enums import AggressorSide, BookAction, BookType, OrderSide, RecordFlag
from nautilus_trader.model.identifiers import InstrumentId, TradeId
from nautilus_trader.model.objects import Price, Quantity

PIN="1.231.0"


def exchange_ns(s, backup):
    if s is None:
        return backup
    m=re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?Z",s)
    if not m:
        raise ValueError(f"unrecognized Kraken UTC exchange timestamp: {s!r}")
    seconds=calendar.timegm(datetime.fromisoformat(m[1]).utctimetuple())
    return seconds*10**9+int((m[2] or "").ljust(9,"0"))


def decs(native):
    return native.as_decimal() if native is not None else None


def price(text):
    return Price.from_str(format(Decimal(text),'f'))


def qty(text):
    return Quantity.from_str(format(Decimal(text),'f'))


def verify_book(book, now):
    for side, price, quantity in (("bids",book.best_bid_price(),book.best_bid_size()),
                                   ("asks",book.best_ask_price(),book.best_ask_size())):
        an=next(iter(now[side].items()),None)
        if an:
            assert (decs(price),decs(quantity))==(an[0],Decimal(an[1][1])), (side,decs(price),decs(quantity),an)
        else:
            assert price is None and quantity is None
        levels=getattr(book,side)()
        assert {k.price.as_decimal():sum(o.size.as_decimal() for o in k.orders()) for k in levels}=={p:Decimal(v[1]) for p,v in now[side].items()}


def adapter(path: Path):
    assert nautilus_trader.__version__==PIN, f"tested only on NautilusTrader {PIN}"
    native={}
    marker={}
    previous={}
    counts=Counter()
    identity={}
    checksum=hashlib.sha256()
    with path.open('rb') as fp:
        for line in fp:
            checksum.update(line)
            d=json.loads(line)
            symbol=d['symbol']
            identity.setdefault(symbol,InstrumentId.from_str(f"{symbol}.KRAKEN"))
            iid=identity[symbol]
            init=d['recv_ns']; e=exchange_ns(d['exchange_ts'],init)
            if d['exchange_ts'] is None:
                counts['exchange_ts_absent_use_recv']+=1
            if e>init:
                counts['exchange_ts_after_recv']+=1
            key=(d['boot'],d['session'])
            if d['kind']=='trade':
                side=AggressorSide.BUYER if d['taker_side']=='buy' else AggressorSide.SELLER
                x=TradeTick(iid,price(d['price']),qty(d['qty']),side,
                            TradeId(str(d['trade_id'])),e,init)
                assert x.ts_event==e and x.ts_init==init and x.aggressor_side==side
                counts[f'trade:{symbol}']+=1
                continue
            assert d['kind']=='book'
            snapshot=d['source_type']=='snapshot'
            if marker.get(symbol)!=key:
                assert snapshot, f"new session has no book snapshot for {symbol}"
                native[symbol]=OrderBook(iid,BookType.L2_MBP)
                previous[symbol]={'bids':{},'asks':{}}
                marker[symbol]=key
            book=native[symbol]
            old=previous[symbol]
            now={s:{Decimal(p):(p,q) for p,q in d[s]} for s in ('bids','asks')}
            seq=d['frame']  # collector frame ordinal, not an exchange-assigned book sequence.
            changes=[]
            if snapshot:
                changes.append((BookAction.CLEAR,None))
                old={'bids':{},'asks':{}}
            else:
                for k,side in (('bids',OrderSide.BUY),('asks',OrderSide.SELL)):
                    for px,(p,q) in old[k].items():
                        if px not in now[k]:
                            changes.append((BookAction.DELETE,BookOrder(side,price(p),qty("0"),0)))
            for k,side in (('bids',OrderSide.BUY),('asks',OrderSide.SELL)):
                for px,(p,q) in now[k].items():
                    if px not in old[k] or Decimal(q)!=Decimal(old[k][px][1]):
                        changes.append((BookAction.UPDATE,BookOrder(side,price(p),qty(q),0)))
            if changes:
                payload=[]
                for idx,(act,order) in enumerate(changes):
                    flags=int(RecordFlag.F_MBP)
                    if snapshot:
                        flags|=int(RecordFlag.F_SNAPSHOT)
                    if idx==len(changes)-1:
                        flags|=int(RecordFlag.F_LAST)
                    payload.append(OrderBookDelta(iid,act,order,flags,seq,e,init))
                book.apply_deltas(OrderBookDeltas(iid,payload))
                counts[f'native_delta_batches:{symbol}']+=1
                counts['native_deltas']+=len(payload)
            book.check_integrity()
            verify_book(book,now)
            previous[symbol]=now
            counts[f'full_depth_states:{symbol}']+=1
    return {'version':PIN,'native_order_book_valid':True,'input_sha256':checksum.hexdigest(),'counts':dict(sorted(counts.items())),
            'scope':'Nautilus L2 reconstruction and signed TradeTick conversion, not a fill or strategy backtest'}


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("canonical_events",type=Path)
    args=ap.parse_args()
    print(json.dumps(adapter(args.canonical_events),sort_keys=True,indent=2))
