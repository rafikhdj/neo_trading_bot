"""Reconstruct genuine Kraken L2 and trade lanes from public Parquet shards.

Missing hour, missing seed, stale or crossed book => no events until a full
snapshot. A vendor file without the exchange CRC cannot certify continuity.
"""
from collections import Counter
from decimal import Decimal
from hashlib import file_digest
from itertools import groupby
from pathlib import Path
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from sortedcontainers import SortedDict

NS=10**9
GAP=2*NS
DEPTH=1000
TRADE_FLOW_N=20
BOOK_COLS=['received_time','transaction_time','event_type','symbol','side','price','quantity']
TRADE_COLS=['received_time','trade_id','symbol','price','quantity','is_buyer_maker']


def digest(path):
    with open(path,'rb') as f:
        return file_digest(f,'sha256').hexdigest()


def book_tape(paths, pair, start, end):
    counted=Counter()
    books={'bid':SortedDict(),'ask':SortedDict()}
    prior=None
    current=0
    active=False
    out=[]
    invalid_at=[]
    for path in paths:
        f=pq.ParquetFile(path)
        # One shard at a time; rows sharing a frame key must not be split.
        d=f.read(columns=BOOK_COLS).to_pandas()
        assert d.received_time.is_monotonic_increasing, "non-monotonic book receipt clock"
        assert set(d.symbol)=={pair}, f"unexpected symbol in {Path(path).name}"
        for (t,event_time,kind), frame in groupby(d.itertuples(index=False,name=None),key=lambda x:(x[0],None if pd.isna(x[1]) else x[1],x[2])):
            assert prior is None or t>=prior, "unordered/doubled L2 shards"
            if t>=end:
                break
            if prior is not None and t-prior>GAP:
                invalid_at.append(prior+GAP)
                active=False
                counted['silences_over_2s']+=1
                counted['max_silence_ns']=max(counted['max_silence_ns'],t-prior)
            prior=t
            if kind not in ('snapshot','update'):
                raise ValueError(f'unknown L2 event kind: {kind}')
            if kind=='snapshot':
                invalid_at.append(t)
                for b in books.values():
                    b.clear()
                counted['snapshots']+=1
                active=False
            elif not active:
                if t>=start:
                    counted['unseeded_updates_in_window']+=1
                continue
            invalid=False
            for _,_,_,_,side,p,q in frame:
                px,qty=Decimal(p),Decimal(q)
                if side not in books or not px.is_finite() or not qty.is_finite() or px<=0 or qty<0:
                    invalid=True
                    break
                if qty:
                    books[side][px]=qty
                else:
                    books[side].pop(px,None)
            if invalid:
                invalid_at.append(t)
                counted['invalid_frames']+=1
                active=False
                continue
            if kind=='snapshot':
                if any(len(side)!=DEPTH for side in books.values()):
                    counted['incomplete_snapshots']+=1
                    continue
                current+=1
                active=True
            a,b=books['ask'],books['bid']
            while len(a)>DEPTH: a.popitem(-1)
            while len(b)>DEPTH: b.popitem(0)
            if min(len(a),len(b))<5 or b.peekitem(-1)[0]>=a.peekitem(0)[0]:
                invalid_at.append(t)
                counted['invalid_or_crossed_books']+=1
                active=False
                continue
            if t<start or kind=='snapshot':
                continue
            bid,ask=float(b.peekitem(-1)[0]),float(a.peekitem(0)[0])
            bid5=sum(float(b.peekitem(-1-i)[1]) for i in range(5))
            ask5=sum(float(a.peekitem(i)[1]) for i in range(5))
            mid=(bid+ask)/2
            out.append((t,current,mid,(ask-bid)/mid,(bid5-ask5)/(bid5+ask5)))
    frame=pd.DataFrame(out,columns=['t','segment','mid','spread','obi5'])
    frame.attrs['invalid_at']=sorted(set(invalid_at))
    counted['eligible_updates']=len(frame)
    if len(frame):
        if not frame.t.is_monotonic_increasing:
            raise ValueError("book lane not chronological")
        frame['return']=frame.groupby('segment',sort=False)['mid'].transform(lambda x:np.log(x).diff())
    else:
        frame['return']=pd.Series(dtype=float)
    return frame,dict(counted)


def asof_book(book,target,*,strict):
    qt=np.asarray(book.t,dtype=np.int64)
    t=np.asarray(target,dtype=np.int64)
    out_mid=np.full(t.shape,np.nan)
    out_seg=np.full(t.shape,-1,dtype=np.int64)
    if len(qt)==0:
        return out_mid,out_seg
    ix=np.searchsorted(qt,t,side='left' if strict else 'right')-1
    safe=ix.clip(min=0)
    ok=(ix>=0)&(t-qt[safe]<=GAP)
    guards=np.array(book.attrs.get('invalid_at',[]),dtype=np.int64)
    if guards.size:
        g=np.searchsorted(guards,t,side='right')-1
        ok &= (g<0) | (qt[safe]>guards[g.clip(min=0)])
    out_mid[ok]=book.mid.to_numpy()[safe[ok]]
    out_seg[ok]=book.segment.to_numpy(dtype=np.int64)[safe[ok]]
    return out_mid,out_seg


def trade_tape(paths,pair,start,end,book):
    counts=Counter()
    seen={}
    segment=0
    prior=None
    last_id=None
    out=[]
    for path in paths:
        d=pq.read_table(path,columns=TRADE_COLS).to_pandas()
        assert d.received_time.is_monotonic_increasing and set(d.symbol)=={pair}, "invalid trade stream"
        for t,tid,_,px,q,maker in d.itertuples(index=False,name=None):
            if not start<=t<end:
                continue
            if prior is not None and t<prior:
                raise ValueError("out-of-order hour")
            if tid is None or pd.isna(tid) or maker is None or pd.isna(maker):
                counts['unknown_direction_or_id']+=1
                last_id=None
                continue
            ux=(Decimal(px),Decimal(q),bool(maker))
            if tid in seen:
                if seen[tid]!=ux:
                    raise ValueError("conflicting duplicate trade ID")
                counts['duplicates_removed']+=1
                continue
            seen[tid]=ux
            if not all(x.is_finite() and x>0 for x in ux[:2]):
                counts['invalid_trade_values']+=1
                last_id=None
                continue
            consecutive=last_id is not None and tid==last_id+1
            if not consecutive:
                counts['id_discontinuities']+=int(prior is not None)
                segment+=1
            notion=float(ux[0]*ux[1])
            out.append((t,segment,notion,-notion if maker else notion,(t-prior)/NS if consecutive else np.nan,float(ux[0])))
            prior,last_id=t,tid
    trades=pd.DataFrame(out,columns=['t','segment','volume_eur','signed_eur','intertrade_s','last_trade_price'])
    trades['mid'],trades['book_segment']=asof_book(book,trades.t,strict=True)
    trend=trades.groupby('segment',sort=False)
    signed=trend.signed_eur.transform(lambda x:x.rolling(TRADE_FLOW_N,min_periods=TRADE_FLOW_N).sum())
    gross=trend.volume_eur.transform(lambda x:x.rolling(TRADE_FLOW_N,min_periods=TRADE_FLOW_N).sum())
    trades['tfi20']=signed/gross
    counts['trades']=len(trades)
    counts['trades_with_fresh_prior_book']=int(trades.mid.notna().sum())
    return trades,dict(counts)
