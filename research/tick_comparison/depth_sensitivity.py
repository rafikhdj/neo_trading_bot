#!/usr/bin/env python3
"""One-day BTC L2 capacity sensitivity of the same matched 5-minute intentions."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR
import gzip
from itertools import groupby
import json
from pathlib import Path
import re

import numpy as np
from sortedcontainers import SortedDict

from .matched import (ALLOCATION,BAR,EXPERIMENTS,FEE,FUNDS,MIN_EUR,MIN_QTY,PRICE_TICK,QTY_TICK,SLIP,
                     aggregate,hashfile,intents,prepare,round_step)


def check_source(path):
    headers=path.with_suffix(path.suffix+'.headers').read_text()
    tags=re.findall(r'^x-amz-meta-md5:\s*([0-9a-f]{32})\s*$',headers,flags=re.M|re.I)
    tags=tags or re.findall(r'^etag:\s*"([0-9a-f]{32})"\s*$',headers,flags=re.M|re.I)
    if not tags or set(x.lower() for x in tags)!={hashfile(path,'md5')}:
        raise ValueError(f"{path.name}: provider MD5 verification failed")
    return hashfile(path,'sha256')


def snapshots(path, requested, symbol="BTC/EUR"):
    book={'bid':SortedDict(),'ask':SortedDict()}
    hashes=check_source(path)
    data={};counts=Counter()
    active=False
    in_snap=False
    last=-1
    with gzip.open(path,'rt',encoding='utf-8',newline='') as f:
        csvr=csv.reader(f)
        assert next(csvr)==['exchange','symbol','timestamp','local_timestamp','is_snapshot','side','price','amount']
        for time,batch in groupby(csvr,key=lambda row:row[3]):
            t=int(time)
            if t<last:raise ValueError("provider receive timestamp regressed")
            stale=t-last>10_000_000 and last>=0
            last=t
            if stale: counts['l2_silence_over_10s']+=1
            for ex,s,x,local,snap,side,price,amt in batch:
                if ex!='kraken' or s!=symbol or int(x)>t or side not in book or snap not in ('true','false'):
                    raise ValueError("invalid or mixed L2 source")
                snapshot=snap=='true'
                if snapshot and not in_snap:
                    for sidebook in book.values():sidebook.clear()
                    counts['snapshot_reset']+=1
                    active=True
                in_snap=snapshot
                if not active:
                    counts['ignored_rows_before_snapshot']+=1
                    continue
                p,q=float(price),float(amt)
                if p<=0 or q<0 or not np.isfinite(p) or not np.isfinite(q):
                    raise ValueError("invalid L2 depth price or size")
                if q==0:
                    book[side].pop(p,None)
                else:
                    book[side][p]=q
                counts['rows_processed']+=1
            for side,prices in book.items():
                while len(prices)>1000:
                    prices.popitem(-1 if side=='ask' else 0)
            if t not in requested or not active:
                continue
            if not book['bid'] or not book['ask'] or book['bid'].peekitem(-1)[0]>=book['ask'].peekitem(0)[0]:
                counts['unusable_l2_state_at_requested_receive_time']+=1
                continue
            qa=requested[t]
            a,p=book['ask'].peekitem(0)
            b,q=book['bid'].peekitem(-1)
            if not (a==qa.ask and b==qa.bid and abs(p-qa.ask_qty)<1e-10 and abs(q-qa.bid_qty)<1e-10):
                counts['quote_depth_bbo_mismatch']+=1
                continue
            data[t]={'ask':list(book['ask'].items()),'bid':list(reversed(list(book['bid'].items())))}
    return data,dict(counts),hashes


def walk_sell(size,bids):
    amount=D("0")
    for p,q in bids:
        filled=min(size,D(str(q)))
        amount+=filled*round_step(D(str(p))*(1-SLIP),PRICE_TICK,ROUND_FLOOR)
        size-=filled
        if size==0:return amount
    return None


def walk_buy(budget,asks):
    spend=D("0");size=D("0")
    for p,q in asks:
        px=round_step(D(str(p))*(1+SLIP),PRICE_TICK,ROUND_CEILING)
        best=round_step(budget/(px*(1+FEE)),QTY_TICK,ROUND_FLOOR)
        fill=min(best,D(str(q)))
        if fill<=0:return (size,spend) if size>0 else None
        row_cost=fill*px
        budget-=row_cost*(1+FEE)
        spend+=row_cost
        size+=fill
        if fill==best:return size,spend
    return None


def depth_trial(groups,mods,path):
    date,epoch,bars,q,_=next(g for g in groups if g[0]=='2026-10-01')
    intent={n:intents(bars,m,EXPERIMENTS[n],set()) for n,(m,_) in mods.items()}
    at={}
    for pairs in intent.values():
        for i,j,_ in pairs:
            for z in (i,j):
                time=epoch+z*BAR
                a,b=q.at(time)
                if b is None: at[time+a.delay_us]=a
    rec,quality,sha=snapshots(path,at)
    data={'date':date,'method':'sanity check: observed quote and reconstructed L2 must have the same provider receipt time, price and size. Walk accessible amounts after matching. No historical checksum rows nor actual fills. Paired hindsight coverage, not a deployable portfolio.',
          'source_sha256':sha,'check_count':len(at),'matching_books':len(rec),'book_quality':quality,'results':{}}
    for n,pairs in intent.items():
        cash=FUNDS; rr=[];miss=Counter(); rescued=0
        for i,j,_ in pairs:
            v,w=epoch+i*BAR,epoch+j*BAR
            qa,ra=q.at(v);qb,rb=q.at(w)
            if ra or rb:
                miss['bbo_unobserved_at_latency']+=1
                continue
            sa,sb=rec.get(v+qa.delay_us),rec.get(w+qb.delay_us)
            if not sa or not sb:
                miss['l2_exact_match_unavailable']+=1
                continue
            fill=walk_buy(cash*ALLOCATION,sa['ask'])
            if fill is None:
                miss['visible_ask_depth_insufficient']+=1
                continue
            size,spent=fill
            received=walk_sell(size,sb['bid'])
            if received is None:
                miss['visible_bid_depth_insufficient']+=1
                continue
            if size<MIN_QTY or min(spent,received)<MIN_EUR:
                miss['market_minimum']+=1
                continue
            rescued+=int(size>D(str(qa.ask_qty)) or size>D(str(qb.bid_qty)))
            fees=(spent+received)*FEE
            pnl=received-spent-fees
            cash+=pnl
            rr.append(float(10000*pnl/(spent*(1+FEE))))
        data['results'][n]={'total_intended':len(pairs),'paired_l2':len(rr),'rescued_by_deeper_levels_at_l2_quantity':rescued,
                            'net_bps':float(np.mean(rr)) if rr else None,'exclusions':dict(miss)}
    return data


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('data',type=Path);cli.add_argument('repo',type=Path);cli.add_argument('l2',type=Path);cli.add_argument('out',type=Path)
    p=cli.parse_args()
    groups,mods,_=prepare(p.data,p.repo)
    d=depth_trial(groups,mods,p.l2)
    p.out.write_text(json.dumps(d,indent=2,sort_keys=True)+'\n')
    print(json.dumps(d,indent=2,sort_keys=True))
