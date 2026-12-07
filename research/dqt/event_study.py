"""Offline-only Phase 1 of native-event DQT. Never resample ticks."""
from __future__ import annotations

import argparse
from pathlib import Path
import json

import numpy as np
import pandas as pd

from .event_tape import NS, asof_book, book_tape, digest, trade_tape
from .study import K,TAIL,stats

WINDOWS=(20,50,100,250,500)
EVENT_H=(1,10,50,100,500)
SECONDS_H=(1,10,60,300,1800,3600)
FEATURES={'mid':'book','return':'book','spread':'book','obi5':'book',
          'volume_eur':'trades','tfi20':'trades','intertrade_s':'trades'}
PRIMARY={'n':100,'k':2.,'h':'s60','second_primary':'e50'}
# Require fresh samples in substantially more time blocks before phase 2.
MIN_DAYS=10
MIN_DISJOINT=100
SHIFT_NS=900*NS
BOOT_BLOCK_NS=6*3600*NS


def scores(x,n):
    """Previous N valid consecutive events only; exact tie-aware CDF rank."""
    s=pd.Series(np.asarray(x,dtype=float))
    past=s.shift(1).rolling(n,min_periods=n)
    avg,sd=past.mean().to_numpy(),past.std(ddof=1).to_numpy()
    prange=(past.max()-past.min()).to_numpy()
    # Ignore numerical variance when the full past window was constant.
    sd=np.where(prange!=0,sd,0.)
    with np.errstate(divide='ignore',invalid='ignore'):
        z=np.where((sd>0)&np.isfinite(x),(x-avg)/sd,np.nan)
    # Average rank among N+1, subtract own observation before normalization.
    rank=(s.rolling(n+1,min_periods=n+1).rank(method='average').to_numpy()-1.)/n
    q={p:(past.quantile(p).to_numpy(),past.quantile(1-p).to_numpy()) for p in TAIL}
    return {'mean':avg,'sd':sd,'z':z,'midrank':rank,'q':q}


def labels(lane,book,*,is_book,end):
    t=lane.t.to_numpy(dtype=np.int64)
    seg=lane.segment.to_numpy(dtype=np.int64)
    bookseg=(lane.segment if is_book else lane.book_segment).to_numpy(dtype=np.int64)
    m=lane.mid.to_numpy(dtype=float)
    result={}
    for n in EVENT_H:
        y=np.full(len(lane),np.nan)
        cut=np.copy(t)
        if n<len(y):
            ok=(seg[n:]==seg[:-n])&(bookseg[n:]==bookseg[:-n])&(bookseg[:-n]>=0)
            y[:-n]=np.where(ok,1e4*np.log(m[n:]/m[:-n]),np.nan)
            cut[:-n]=t[n:]
        result[f'e{n}']=y,cut
    for ns in SECONDS_H:
        target=t+ns*NS
        fm,fs=asof_book(book,target,strict=False)
        ok=(target<end)&(bookseg==fs)&(bookseg>=0)
        result[f's{ns}']=np.where(ok,1e4*np.log(fm/m),np.nan),target
    return result


def entries(mask):
    return mask & ~np.r_[False,mask[:-1]] if len(mask) else mask


def thin(mask,t,end):
    chosen=[]
    after=-1
    for j in np.flatnonzero(mask):
        if t[j]>after:
            chosen.append(j)
            after=end[j]
    return np.asarray(chosen,dtype=np.int64)


def analyse_feature(lane,labs,feature):
    # Recompute after each observed lane discontinuity; do not concatenate raw histories.
    t=lane.t.to_numpy(dtype=np.int64)
    s=lane.segment.to_numpy(dtype=np.int64)
    x=lane[feature].to_numpy(dtype=float)
    rows=[]
    cal=[]
    ends=np.r_[0,np.flatnonzero(np.diff(s))+1,len(x)] if len(x) else np.array([0])
    for n in WINDOWS:
        sarrays=[]
        for a,b in zip(ends[:-1],ends[1:]):
            if b-a>n:
                v=scores(x[a:b],n)
                sarrays.append((a,b,v))
        if not sarrays:
            continue
        def assemble(name,p=None):
            a=np.full(len(x),np.nan)
            for i,j,d in sarrays:
                a[i:j]=d[name] if p is None else d['q'][p[0]][p[1]]
            return a
        z=assemble('z')
        rank=assemble('midrank')
        sd=assemble('sd')
        constant_count=int(np.sum((sd==0)&np.isfinite(rank)))
        cal.append({'n':n,'eligible_rank':int(np.isfinite(rank).sum()),'valid_z':int(np.isfinite(z).sum()),
                    'constant_prior_windows':constant_count,'obs_equals_central_rank':int(np.sum(rank==.5))})
        method_masks={'z':np.isfinite(z),'empirical':np.isfinite(rank)}
        references={}
        for method, good in method_masks.items():
            references[method]={}
            for h,(y,end) in labs.items():
                ref=thin(good&np.isfinite(y),t,end)
                references[method][h]=stats(y[ref])
        for k,p in zip(K,TAIL):
            lo,hi=assemble('q',(p,0)),assemble('q',(p,1))
            cases=[('z',np.isfinite(z),z < -k,z > k,True),
                   ('empirical',np.isfinite(rank),x<lo,x>hi,n*p>=1)]
            for model,good,low,high,resolved in cases:
                for side,raw in ((-1,low),(1,high)):
                    sig=raw&good
                    e=entries(sig)
                    if len(e)>1:
                        e[1:] |= sig[1:]&(s[1:]!=s[:-1])
                    rr={'n':n,'k':k,'method':model,'side':side,'tail_expected_gaussian':p,
                        'tail_resolution_supported':resolved,'opportunities':int(good.sum()),'anomalies':int(sig.sum()),
                        'crossings':int(e.sum()),'outcomes':{}}
                    for h,(y,end) in labs.items():
                        use=good&np.isfinite(y)
                        j=thin(use&e,t,end)
                        # Matched same-sign placebo uses a genuine next event >=15min later;
                        # reject delayed placebos across a data reset or more than 5s late.
                        u=np.searchsorted(t,t[j]+SHIFT_NS,side='left')
                        zt=u<len(t)
                        js=j[zt];us=u[zt]
                        m=np.isfinite(y[us])&(t[us]-t[js]-SHIFT_NS<=5*NS)&(s[us]==s[js])
                        js,us=js[m],us[m]
                        summary={'reference':references[model][h],'event':stats(y[j],t[j]//BOOT_BLOCK_NS),
                                 'placebo_matched':stats(y[js]-y[us],t[js]//BOOT_BLOCK_NS),
                                 'all_labeled_crossings':int(np.sum(use&e)),
                                 'median_elapsed_seconds':float(np.median((end[j]-t[j])/NS)) if len(j) else None}
                        rr['outcomes'][h]=summary
                    rows.append(rr)
    return {'rank_quality':cal,'cells':rows}


def run(config):
    records=[]
    for sample in config:
        start=pd.Timestamp(sample['start']).value;end=pd.Timestamp(sample['end']).value
        if not (0 < end-start <= 86400*NS):
            raise ValueError('each sample must be at most one day')
        book,bmeta=book_tape(sample['book'],sample['asset'],start,end)
        tr,tmeta=trade_tape(sample['trades'],sample['asset'],start,end,book)
        ba=labels(book,book,is_book=True,end=end)
        ta=labels(tr,book,is_book=False,end=end)
        entry={k:sample[k] for k in ('phase','asset','start','end')}
        entry.update(book_quality=bmeta,trades_quality=tmeta,features={},
                     input_sha256={Path(p).name:digest(p) for p in sample['book']+sample['trades']})
        for f,l in FEATURES.items():
            entry['features'][f]=analyse_feature(book if l=='book' else tr, ba if l=='book' else ta,f)
        records.append(entry)
        print(f'{entry["phase"]} {entry["asset"]}: {len(book)} updates, {len(tr)} trades',flush=True)
    test_dates=sorted({a['start'][:10] for a in records if a['phase']=='test'})
    return {'protocol':'event-dqt-v1','primary':PRIMARY,'windows':WINDOWS,'thresholds':K,
            'horizons':{'events':EVENT_H,'seconds':SECONDS_H},'records':records,
            'phase_2_allowed':False,'phase_3_allowed':False,
            'coverage_gate':{'test_dates':test_dates,'minimum_dates':MIN_DAYS,'minimum_disjoint_events':MIN_DISJOINT,
                 'note':'Minimum coverage is necessary, never sufficient for promotion; this module does not promote or trade.'},
            'code_sha256':{f.name:digest(f) for f in [Path(__file__),Path(__file__).with_name('event_tape.py')]}}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',required=True,type=Path)
    p.add_argument('--out',required=True,type=Path)
    a=p.parse_args()
    a.out.parent.mkdir(parents=True,exist_ok=True)
    a.out.write_text(json.dumps(run(json.loads(a.config.read_text())),indent=2,allow_nan=False)+"\n")

if __name__=='__main__':
    main()
