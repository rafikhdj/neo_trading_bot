"""Causal multi-stream features and progressively weighted DQT pilot. Offline."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd

from .event_study import WINDOWS, scores
from .event_tape import NS, GAP, asof_book, book_tape, trade_tape, digest

BOOK=('mid','return','spread','obi5')
TRADES=('last_trade_price','volume_eur','signed_eur','tfi20','intertrade_s')
FEATURES=BOOK+TRADES
PRIMARY_WINDOW=100
HORIZONS=('e50','e100','s30','s60','s300')
TRADE_AGE=60*NS
MIN_FIT=40
MIN_FINAL_DAYS=10
MARGIN_PB=5.
RIDGE=.1
LASSO_RELATIVE=.15
MANUAL=np.array([0.,-.35,0.,.35,0.,0.,0.,.30,0.])
EQUAL=np.sign(MANUAL)/np.sum(MANUAL!=0)
INDIVIDUAL=np.array([0.,-1.,0.,0.,0.,0.,0.,0.,0.])
FEE=.008


def lane_scores(lane,columns,width):
    result=np.full((len(lane),len(columns)),np.nan)
    ranks=np.full(result.shape,np.nan)
    diagnostics={}
    boundaries=np.r_[0,np.flatnonzero(np.diff(lane.segment.to_numpy()))+1,len(lane)]
    for k,name in enumerate(columns):
        supported=0
        for a,b in zip(boundaries[:-1],boundaries[1:]):
            if b-a<=width:
                continue
            v=scores(lane[name].to_numpy(dtype=float)[a:b],width)
            result[a:b,k]=v['z']
            ranks[a:b,k]=v['midrank']
            supported+=sum(int(np.isfinite(upper).sum()) for lower,upper in v['q'].values())
        diagnostics[name]={'valid_z':int(np.isfinite(result[:,k]).sum()),
                           'valid_rank':int(np.isfinite(ranks[:,k]).sum()),
                           'valid_empirical_threshold_instances':supported}
    return result,ranks,diagnostics


def synchronize(book,trades,bz,tz):
    """Own event by index (even at a tie); other lane strictly before timestamp."""
    bt=book.t.to_numpy(dtype=np.int64)
    tt=trades.t.to_numpy(dtype=np.int64)
    all_t=np.r_[bt,tt]
    all_i=np.r_[np.arange(len(bt)),np.arange(len(tt))]
    is_book=np.r_[np.ones(len(bt),dtype=bool),np.zeros(len(tt),dtype=bool)]
    order=np.argsort(all_t,kind='stable')
    t,idx,ib=all_t[order],all_i[order],is_book[order]
    bi=np.where(ib,idx,np.searchsorted(bt,t,side='left')-1)
    ti=np.where(~ib,idx,np.searchsorted(tt,t,side='left')-1)
    bmat=np.full((len(t),bz.shape[1]),np.nan)
    tmat=np.full((len(t),tz.shape[1]),np.nan)
    bm=np.full(len(t),np.nan)
    bg=np.full(len(t),-1,dtype=np.int64)
    sx=np.full(len(t),np.nan)
    if len(bt):
        _, guarded_segment=asof_book(book,t,strict=True)
        b_safe=bi.clip(min=0)
        valid=(bi>=0)&((t-bt[b_safe])<=GAP)&(ib | (guarded_segment>=0))
        bmat[valid]=bz[b_safe[valid]]
        for k,src in (('mid',bm),('segment',bg),('spread',sx)):
            src[valid]=book[k].to_numpy()[b_safe[valid]]
    if len(tt):
        s=ti.clip(min=0)
        ok=(ti>=0)&((t-tt[s])<=TRADE_AGE)
        tmat[ok]=tz[s[ok]]
    return {'t':t,'book':ib,'bi':bi,'ti':ti,'x':np.column_stack([bmat,tmat]),'mid':bm,
            'book_segment':bg,'spread':sx}


def forward(data,book,key,end):
    t,bi,m,g=(data[k] for k in ('t','bi','mid','book_segment'))
    if key.startswith('s'):
        final=t+int(key[1:])*NS
        fm,fg=asof_book(book,final,strict=False)
    else:
        pos=bi+int(key[1:])
        ok=(bi>=0)&(pos<len(book))
        final=np.full(len(t),end,dtype=np.int64)
        fm=np.full(len(t),np.nan)
        fg=np.full(len(t),-1,dtype=np.int64)
        final[ok]=book.t.to_numpy()[pos[ok]]
        fm[ok]=book.mid.to_numpy()[pos[ok]]
        fg[ok]=book.segment.to_numpy()[pos[ok]]
    return np.where((final>t)&(final<end)&(g>=0)&(g==fg),1e4*np.log(fm/m),np.nan),final


def eligible_indices(t,end,valid):
    """Keep actual event times, greedily discard intersecting label intervals."""
    j=np.flatnonzero(valid)
    out=[];cursor=0
    known=t[j]
    while cursor<len(j):
        i=j[cursor];out.append(i)
        cursor=max(cursor+1,int(np.searchsorted(known,end[i],side='right')))
    return np.array(out,dtype=np.int64)


def fit(x,y,kind):
    avg=x.mean(axis=0)
    sd=x.std(axis=0)
    sd=np.where(sd>1e-12,sd,1.)
    design=(x-avg)/sd
    target=y-y.mean()
    d=design.shape[1];m=len(y)
    if kind=='ols':
        w=np.linalg.lstsq(design,target,rcond=1e-9)[0]
    elif kind=='ridge':
        w=np.linalg.solve(design.T@design/m+RIDGE*np.eye(d),design.T@target/m)
    elif kind=='lasso':
        w=np.zeros(d)
        strength=LASSO_RELATIVE*np.max(np.abs(design.T@target/m))
        norm=np.mean(design**2,axis=0)
        err=target.copy()
        for _ in range(1000):
            prev=w.copy()
            for i,c in enumerate(design.T):
                if norm[i]<1e-12:
                    continue
                err+=c*w[i]
                grad=float(c@err/m)
                w[i]=np.sign(grad)*max(abs(grad)-strength,0.)/norm[i]
                err-=c*w[i]
            if np.max(np.abs(w-prev))<1e-6:
                break
        else:
            raise ValueError('lasso did not converge')
    else:
        raise ValueError(kind)
    beta=w/sd
    return float(y.mean()-avg@beta),beta


def quality(y,pred):
    rmse=float(np.sqrt(np.mean((y-pred)**2)))
    z=float(np.mean(y*y))
    s=np.abs(y)>1e-10
    return {'n':len(y),'rmse_pb':rmse,'mae_pb':float(np.mean(np.abs(y-pred))),
            'r2_vs_zero':float(1-np.mean((y-pred)**2)/z) if z else None,
            'nonzero_direction_accuracy':float(np.mean(np.sign(y[s])==np.sign(pred[s]))) if s.any() else None}


def hurdle(spread,pair):
    slip=.0025 if pair.startswith('SOL/') else .001
    return 1e4*np.log((1+FEE)*(1+slip)*(1+spread/2)/((1-FEE)*(1-slip)*(1-spread/2)))+MARGIN_PB


def crossings(passed,segments,observed):
    # A missing or first value is not proof that the score was below the threshold.
    out=np.zeros(len(passed),dtype=bool)
    out[1:]=passed[1:] & ~passed[:-1] & observed[:-1] & (segments[1:]==segments[:-1])
    return out


def evaluate(frames):
    days=sorted({f['day'] for f in frames})
    result=[]
    for d in days:
        jobs=[q for q in frames if q['day']==d and q['phase'] in ('validation','test')]
        prior=[q for q in frames if q['day']<d]
        if not jobs:
            continue
        cutoff=min(q['start'] for q in jobs)
        for h in HORIZONS:
            xs=[];ys=[];training_dates=[]
            for q in prior:
                v,target=q['labels'][h]
                use=np.isfinite(q['x']).all(axis=1)&np.isfinite(v)&(target<cutoff)
                keep=eligible_indices(q['t'],target,use)
                if len(keep):
                    xs.append(q['x'][keep]);ys.append(v[keep]);training_dates.append(q['day'])
            count=sum(map(len,ys))
            if count<MIN_FIT:
                result.extend({'day':d,'asset':q['asset'],'phase':q['phase'],'h':h,'train_n':count,
                               'train_dates':sorted(set(training_dates)),'status':'insufficient_training'} for q in jobs)
                continue
            x,y=np.concatenate(xs),np.concatenate(ys)
            train_min,train_max=x.min(axis=0),x.max(axis=0)
            regression={m:fit(x,y,m) for m in ('ols','ridge','lasso')}
            fixed={name:fit((x@w).reshape(-1,1),y,'ols') for name,w in
                   (('single_return',INDIVIDUAL),('fixed_equal',EQUAL),('fixed_manual',MANUAL))}
            thresholds={name:{str(a):float(np.quantile(x@w,a)) for a in (.90,.95)} for name,w in
                   (('single_return',INDIVIDUAL),('fixed_equal',EQUAL),('fixed_manual',MANUAL))}
            for q in jobs:
                v,target=q['labels'][h]
                initial=np.isfinite(q['x']).all(axis=1)&np.isfinite(q['mid'])
                keep=eligible_indices(q['t'],target,initial&np.isfinite(v))
                row={'day':d,'phase':q['phase'],'asset':q['asset'],'h':h,'train_n':count,
                     'train_dates':sorted(set(training_dates)),'test_n':len(keep),'status':'ok'}
                if len(keep)==0:
                    row['status']='no_labeled_test_events'
                    result.append(row)
                    continue
                xv=q['x'][keep];yy=v[keep]
                row['baseline']={'zero':quality(yy,np.zeros(len(yy))),
                                 'historical_mean':quality(yy,np.full(len(yy),y.mean()))}
                row['methods']={}
                for name,w in (('single_return',INDIVIDUAL),('fixed_equal',EQUAL),('fixed_manual',MANUAL)):
                    s=q['x']@w
                    off,coef=fixed[name]
                    pr=off+coef[0]*s
                    rr=quality(yy,pr[keep])
                    rr['training_score_quantiles']=thresholds[name]
                    rr['crossings_not_fills']={k:int((crossings(initial&(s>v),q['book_segment'],initial)
                                                       &(q['spread']<=.0015)).sum()) for k,v in thresholds[name].items()}
                    rr['weights']=dict(zip(FEATURES,w.tolist()))
                    row['methods'][name]=rr
                req=initial&(np.sum(q['x'][:,[1,3,7]]*[-1,1,1]>1.,axis=1)>=2)
                row['two_signal_confirmation_crossings_not_fills']=int((crossings(req,q['book_segment'],initial)&(q['spread']<=.0015)).sum())
                for m,(off,beta) in regression.items():
                    pr=off+q['x']@beta
                    here=np.isfinite(pr)&initial
                    gate=here&(pr>hurdle(q['spread'],q['asset']))
                    crossing=crossings(gate,q['book_segment'],here)&(q['spread']<=.0015)
                    ix=np.flatnonzero(crossing)
                    outside=(q['x'][ix]<train_min)|(q['x'][ix]>train_max)
                    maxrow=int(np.nanargmax(np.where(here,pr,np.nan)))
                    observed_union=eligible_indices(q['t'],target,crossing&np.isfinite(v))
                    z=quality(yy,pr[keep])
                    z.update(intercept_pb=off,beta_pb_by_z=dict(zip(FEATURES,beta.tolist())),
                             max_prediction_pb=float(pr[maxrow]),
                             max_prediction_outside_training_features=[name for k,name in enumerate(FEATURES)
                                      if not train_min[k]<=q['x'][maxrow,k]<=train_max[k]],
                             mean_abs_linear_contribution_pb=dict(zip(FEATURES,np.mean(np.abs(xv*beta),axis=0).tolist())),
                             cost_plus_margin_crossings_not_fills=len(ix),
                             crossings_outside_training_feature_range=int(np.sum(outside.any(axis=1))),
                             crossing_nonoverlapping_label_n=len(observed_union),
                             average_realized_mid_label_pb_at_crossing=float(np.mean(v[observed_union])) if len(observed_union) else None)
                    row['methods'][m]=z
                result.append(row)
    return result


def prepare(sample):
    start=pd.Timestamp(sample['start']).value; end=pd.Timestamp(sample['end']).value
    if end<=start or end-start>86400*NS:
        raise ValueError('invalid sample interval')
    bk,bm=book_tape(sample['book'],sample['asset'],start,end)
    tr,tm=trade_tape(sample['trades'],sample['asset'],start,end,bk)
    audits={}
    for n in WINDOWS if sample['phase']=='training' else (PRIMARY_WINDOW,):
        bz,_,bc=lane_scores(bk,BOOK,n)
        tz,_,tc=lane_scores(tr,TRADES,n)
        audits[str(n)]={**bc,**tc}
        if n==PRIMARY_WINDOW:
            sync=synchronize(bk,tr,bz,tz)
    sync.update(day=sample['start'][:10],asset=sample['asset'],phase=sample['phase'],start=start,end=end,
                labels={h:forward(sync,bk,h,end) for h in HORIZONS})
    meta={'asset':sample['asset'],'phase':sample['phase'],'start':sample['start'],'end':sample['end'],
          'book':bm,'trades':tm,'windows':audits,
          'joint_finite_events':int(np.sum(np.isfinite(sync['x']).all(axis=1)&np.isfinite(sync['mid']))),
          'sha256':{Path(p).name:digest(p) for p in sample['book']+sample['trades']}}
    return sync,meta


def save_cache(q,meta,path):
    path.parent.mkdir(parents=True,exist_ok=True)
    fields=['t','x','mid','book_segment','spread']
    data={k:q[k] for k in fields}
    for h,(v,t) in q['labels'].items():
        data.update({'y'+h:v,'end'+h:t})
    np.savez_compressed(path,**data)
    path.with_suffix('.json').write_text(json.dumps(meta,indent=2)+"\n")


def from_cache(path):
    meta=json.loads(path.with_suffix('.json').read_text())
    with np.load(path,allow_pickle=False) as d:
        q={k:d[k] for k in ('t','x','mid','book_segment','spread')}
        q['labels']={h:(d['y'+h],d['end'+h]) for h in HORIZONS}
    q.update(day=meta['start'][:10],asset=meta['asset'],phase=meta['phase'],start=pd.Timestamp(meta['start']).value)
    return q,meta


def report(frames,meta):
    dates={x['day'] for x in frames if x['phase']=='test'}
    forecasts=evaluate(frames)
    stability={}
    for h in HORIZONS:
        for model in ('ols','ridge','lasso'):
            fitted={r['day']:r['methods'][model]['beta_pb_by_z'] for r in forecasts if r['h']==h and r['status']=='ok'}
            if not fitted:
                continue
            stability[f'{h}/{model}']={'by_training_cutoff':fitted,
                'signs_across_folds':{k:sorted({int(np.sign(v[k])) for v in fitted.values()}) for k in FEATURES}}
    return {'method':'DQT adaptive native event research v1','features':FEATURES,'primary_width':PRIMARY_WINDOW,
            'window_coverage_compared_on_training_only':WINDOWS,'horizons':HORIZONS,'fee_per_side':FEE,
            'margin_pb':MARGIN_PB,'spread_cap':.0015,'ridge_alpha_on_standardized_design':RIDGE,
            'lasso_fraction_lambda_max':LASSO_RELATIVE,'run_mode':'diagnostic forecasts; no fills, Nautilus, or orders',
            'model_c_allowed':False,'qualification_note':'Minimum 10 held-out dates, repeatable lift vs null and fixed model, executable magnitude. This CLI does not auto-promote.',
            'heldout_dates':sorted(dates),'audit':meta,'forecasts':forecasts,'coefficient_stability':stability,
            'code_sha256':{f.name:digest(f) for f in [Path(__file__),Path(__file__).with_name('event_tape.py'),Path(__file__).with_name('event_study.py')]}}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    subs=parser.add_subparsers(dest='command',required=True)
    p=subs.add_parser('prepare')
    p.add_argument('--config',type=Path,required=True)
    p.add_argument('--cache',type=Path,required=True)
    p=subs.add_parser('evaluate')
    p.add_argument('--caches',nargs='+',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    a=parser.parse_args()
    if a.command=='prepare':
        q,meta=prepare(json.loads(a.config.read_text()))
        save_cache(q,meta,a.cache)
        print(f"{meta['start']} {meta['asset']}: {meta['joint_finite_events']} joint native observations",flush=True)
    else:
        vals=[from_cache(p) for p in a.caches]
        frames,meta=zip(*vals)
        a.out.parent.mkdir(parents=True,exist_ok=True)
        a.out.write_text(json.dumps(report(frames,meta),indent=2,allow_nan=False)+"\n")

if __name__=='__main__':
    main()
