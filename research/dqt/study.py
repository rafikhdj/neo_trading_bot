"""Offline-only Dynamic Quantile Trading event study on verified Tardis Kraken samples."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date
from hashlib import file_digest
import itertools
import json
from pathlib import Path
import subprocess

import numpy as np
import pandas as pd

from research.microstructure.ridge_horizon_cv import verified_md5

SEC = 1_000_000
DAY = 86400
FREQ = (1, 5, 15, 60)
LOOKBACK_MIN = (5, 15, 30, 60)
HORIZON_MIN = (1, 5, 15, 30, 60, 180)
K = (1.5, 2.0, 2.5, 3.0)
TAIL = (0.06680720126885807, 0.022750131948179195, 0.006209665325776132, 0.0013498980316300933)
# Unit-variance Student with df=5; same theoretical tail probabilities as Gaussian.
STUDENT = (1.3858550663466345, 2.051635027010665, 2.9561294607006783, 4.265765602526053)
PRIMARY = (5, 30, 2.0, 60)
Q_AGE = 30
MAX_OBS_GAP = 120
BLOCK = 6 * 3600
BOOT = 2000
SEED = 42
MIN_REP_DAYS = 10
MIN_BLOCKS = 20
MIN_EPISODES = 100
Z_EDGES = (-np.inf, -3, -2.5, -2, -1.5, 0, 1.5, 2, 2.5, 3, np.inf)
COLS = ["bid_price", "ask_price", "bid_amount", "ask_amount"]


def number(x):
    return float(x) if np.isfinite(x) else None


def audit_times(d, start):
    rx = d.local_timestamp.to_numpy(dtype=np.int64)
    ex = d.timestamp.to_numpy(dtype=np.int64)
    if np.any(np.diff(rx) < 0):
        raise ValueError("non-monotonic receipt time")
    use = (rx >= start) & (rx < start + DAY*SEC) & (ex >= start-SEC) & (ex <= rx+50_000)
    return np.maximum(rx, ex), use


def asset_day(q, tr, day):
    start = int(pd.Timestamp(day, tz="UTC").value//1000)
    grid = start + np.arange(DAY, dtype=np.int64)*SEC
    qtime, valid = audit_times(q, start)
    data = q[COLS].to_numpy(dtype=float)
    valid_values = np.isfinite(data).all(axis=1) & (data>0).all(axis=1) & (data[:, 0]<data[:, 1])
    qt = qtime[valid]
    order = np.argsort(qt, kind="stable")
    qt = qt[order]
    data = data[valid][order]
    quote_ok = valid_values[valid][order]
    if not len(qt):
        raise ValueError("empty usable quotes")
    j = np.searchsorted(qt, grid, side="right")-1
    safe = j.clip(min=0)
    age = (grid-qt[safe])/SEC
    ok = (j>=0) & (age<=Q_AGE) & quote_ok[safe]
    bid, ask, bq, aq = data[safe].T
    mid = (bid+ask)/2
    mid[~ok] = np.nan
    relative_spread = np.where(ok, (ask-bid)/((bid+ask)/2), np.nan)
    obi = np.where(ok, (bq-aq)/(bq+aq), np.nan)
    # A large BBO silence is not proven to be an outage. Conservatively censor
    # any path that crosses it; short unchanged BBOs can still be sampled.
    grid_lapse = (j<0) | (age>MAX_OBS_GAP) | ~quote_ok[safe]
    gaps = np.r_[False, grid_lapse]
    future = {}
    prefix = np.cumsum(gaps, dtype=int)
    for h in HORIZON_MIN:
        n = h*60
        f = np.full(DAY, np.nan)
        path_ok = (prefix[n+1:]-prefix[1:-n]) == 0
        f[:-n] = np.where(path_ok, 1e4*np.log(mid[n:]/mid[:-n]), np.nan)
        future[h] = f

    volume = signed = None
    tmeta = None
    if tr is not None:
        tt, valid_t = audit_times(tr, start)
        ids = pd.to_numeric(tr.id, errors="coerce")
        dup = ids.notna() & ids.duplicated(keep=False)
        if dup.any() and tr[dup].groupby("id")[["side","price","amount"]].nunique().gt(1).any().any():
            raise ValueError("conflicting duplicate trades")
        keep = valid_t & ~(ids.notna() & ids.duplicated(keep="first")).to_numpy()
        sec = ((tt[keep]-start+SEC-1)//SEC)
        buckets = pd.DataFrame({"sec":sec,"pos":np.flatnonzero(keep)}).query("0 <= sec < @DAY")
        pos = buckets.pos.to_numpy()
        raw = tr.iloc[pos]
        x = raw.price.to_numpy(dtype=float)*raw.amount.to_numpy(dtype=float)
        is_buy = raw.side.eq("buy").to_numpy()
        usable = raw.side.isin(["buy","sell"]).to_numpy() & np.isfinite(x) & (x>0)
        base = np.bincount(buckets.sec[usable], weights=x[usable], minlength=DAY)
        tfi = np.bincount(buckets.sec[usable], weights=np.where(is_buy[usable],x[usable],-x[usable]), minlength=DAY)
        # Exclude windows straddling a missing ID, or ambiguous/invalid prints.
        td = buckets.sec.to_numpy()
        bad = np.zeros(DAY,dtype=bool)
        bad[td[~usable]] = True
        bad[np.clip((tr.local_timestamp.to_numpy()[~valid_t]-start)//SEC,0,DAY-1)] = True
        valid_ids = ids.iloc[pos].to_numpy()
        id_gap = np.flatnonzero(np.diff(valid_ids)>1)
        for ii in id_gap:
            a,b = sorted(td[ii:ii+2])
            bad[a:b+1] = True
        volume = np.where(bad,np.nan,base)
        signed = np.where(bad,np.nan,tfi)
        tmeta = {"rows":len(tr),"unique_in_day":len(pos),"id_gap_jumps":int(len(id_gap)),
                 "unknown_ids":int(np.isnan(valid_ids).sum()),"invalid_sides_or_values":int((~usable).sum())}
        # Legacy feed can omit IDs: not used for conditional volume or TFI.
        if tmeta["unknown_ids"]:
            volume = signed = None
    arr = {"mid":mid,"spread":relative_spread,"obi":obi,"volume":volume,"signed":signed,"future":future}
    meta = {"quotes":len(q),"discarded_clock_or_boundary":int((~valid).sum()),"bad_quote_rows":int((~valid_values).sum()),
            "quote_gap_count_over_120s":int(np.sum(np.diff(qt)>MAX_OBS_GAP*SEC)),
            "max_quote_update_gap_s":number(np.diff(qt).max()/SEC) if len(qt)>1 else None,
            "valid_seconds":int(ok.sum()),"valid_label_seconds":{str(k):int(np.isfinite(v).sum()) for k,v in future.items()},
            "trades":tmeta}
    return arr,meta


def estimate(returns, sample_n, *, quantiles=False):
    past = pd.Series(returns).shift(1).rolling(sample_n,min_periods=max(5,int(np.ceil(.95*sample_n))))
    mu, sigma = past.mean().to_numpy(),past.std(ddof=1).to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        z = np.where(sigma>1e-10,(returns-mu)/sigma,np.nan)
    bounds = {}
    if quantiles:
        for p in TAIL:
            # At least one expected observation in each tail at this resolution.
            if .95*sample_n*p>=1:
                bounds[p]=(past.quantile(p).to_numpy(),past.quantile(1-p).to_numpy())
    return z,sigma,bounds


def bootstrap(y, groups):
    if not len(y):
        return None,0
    _,ii=np.unique(groups,return_inverse=True)
    s=np.bincount(ii,weights=y)
    n=np.bincount(ii)
    if len(n)<4:
        return None,len(n)
    rng=np.random.default_rng(SEED)
    isel=rng.integers(len(n),size=(BOOT,len(n)))
    draws=s[isel].sum(axis=1)/n[isel].sum(axis=1)
    return [float(x) for x in np.quantile(draws,[.025,.975])],len(n)


def stats(y, groups=None):
    if not len(y):
        return {"n":0,"mean_pb":None}
    result={"n":len(y),"mean_pb":float(y.mean()),"median_pb":float(np.median(y)),
            "variance_pb2":number(y.var(ddof=1)) if len(y)>1 else None,
            "pct_positive":float(100*np.mean(y>0)),
            "p05_p25_p75_p95_pb":[float(x) for x in np.quantile(y,[.05,.25,.75,.95])]}
    if groups is not None: result["ci95_descriptive_pb"],result["six_hour_blocks"]=bootstrap(y,groups)
    return result


def trailing_feature(x, t, f):
    if x is None:
        return None
    return pd.Series(x).rolling(f,min_periods=f).sum().to_numpy()[t]


def feature_splits(d,t,f,sigma):
    def above_median(x):
        past=pd.Series(x).shift(1).rolling(1800//f,min_periods=int(.8*1800//f)).median().to_numpy()
        return np.where(np.isfinite(x)&np.isfinite(past),np.where(x>past,1.,-1.),np.nan)
    v=trailing_feature(d["volume"],t,f)
    sv=trailing_feature(d["signed"],t,f)
    with np.errstate(divide="ignore",invalid="ignore"):
        tfi=np.where(v>0,sv/v,np.nan) if v is not None else None
    return {"high_spread":above_median(d["spread"][t]),"high_volume":above_median(v) if v is not None else None,
            "obi_sign":np.sign(d["obi"][t]),"tfi_sign":np.sign(tfi) if tfi is not None else None,
            "high_realized_vol":above_median(sigma)}


def phase(day):
    return "estimation" if day < "2026-09-01" else "selection" if day < "2026-11-01" else "validation" if day < "2026-12-01" else "test"


def scan(d, sym, day):
    groups=int(date.fromisoformat(day).toordinal())*4
    main, extras, grid_checks = [], [], []
    for f,w in itertools.product(FREQ,LOOKBACK_MIN):
        primary=(f,w)==PRIMARY[:2]
        if not primary and phase(day)!="selection":
            continue
        t=np.arange(0,DAY,f)
        m=d["mid"][t]
        r=np.r_[np.nan,np.diff(np.log(m))]
        z,sigma,eb=estimate(r,w*60//f,quantiles=primary or phase(day)=="selection")
        finite=np.isfinite(z)
        ix=t//BLOCK+groups
        fs=feature_splits(d,t,f,sigma) if primary else {}
        for k,p,s in zip(K,TAIL,STUDENT):
            if phase(day)!="selection" and k!=PRIMARY[2]: continue
            models={"normal":(z < -k,z > k),"student5":(z < -s,z > s)}
            if p in eb:
                lo,hi=eb[p]
                models["empirical"]=(r<lo,r>hi)
            for method,(low,high) in models.items():
                valid=finite if method!="empirical" else finite&np.isfinite(lo)&np.isfinite(hi)
                for side,mask in zip((-1,1),(low,high)):
                    event=valid&mask
                    grid_checks.append({"asset":sym,"day":day,"phase":phase(day),"freq_s":f,"lookback_min":w,
                                        "k":k,"method":method,"side":side,"opportunities":int(valid.sum()),
                                        "events":int(event.sum()),"expected_rate":p,
                                        "z_skew":number(pd.Series(z[valid]).skew()) if valid.sum()>2 else None,
                                        "z_excess_kurtosis":number(pd.Series(z[valid]).kurt()) if valid.sum()>3 else None})
                    for h in HORIZON_MIN:
                        future=d["future"][h][t]
                        c=event&np.isfinite(future)
                        if phase(day)=="selection":
                            grid_checks[-1][f"n_y{h}"]=int(c.sum())
                            grid_checks[-1][f"mean_y{h}_pb"]=number(future[c].mean()) if c.any() else None
                        if not primary or k!=PRIMARY[2]:
                            continue
                        place=t+BLOCK
                        pla=np.full(len(t),np.nan)
                        ok=place<DAY
                        pla[ok]=d["future"][h][place[ok]]
                        paired=c&np.isfinite(pla)
                        row={"asset":sym,"day":day,"phase":phase(day),"h_min":h,"method":method,"side":side,
                             "event":stats(future[c],ix[c]),"unconditional":stats(future[valid&np.isfinite(future)]),
                             "placebo_pair_difference":stats((future-pla)[paired],ix[paired])}
                        main.append(row)
                        if method=="normal":
                            for name, val in fs.items():
                                if val is None: continue
                                v=side*val if name in ("obi_sign","tfi_sign") else val
                                for level in (-1,1):
                                    eligible=c&(v==level)
                                    extras.append({"asset":sym,"day":day,"phase":phase(day),"condition":name,"level":level,
                                                   "h_min":h,"side":side,"stats":stats(future[eligible],ix[eligible])})
        if primary:
            arrays={"z":z,"groups":ix,"t":t,**{f"y{h}":d["future"][h][t] for h in HORIZON_MIN}}
    return main, extras, grid_checks, arrays


def phase_matrices(sets):
    results={}
    for (ph,sym), parts in sets.items():
        z=np.concatenate([a["z"] for a in parts])
        groups=np.concatenate([a["groups"] for a in parts])
        hs={h:np.concatenate([a[f"y{h}"] for a in parts]) for h in HORIZON_MIN}
        frame=[]
        for lo,hi in zip(Z_EDGES,Z_EDGES[1:]):
            targeted=(z>=lo)&(z<hi)
            row={"lo":number(lo),"hi":number(hi)}
            for h,y in hs.items():
                m=targeted&np.isfinite(y)
                row[str(h)]=stats(y[m],groups[m])
            frame.append(row)
        # Trajectories are computed on the same at-event sample for all horizons.
        common=np.isfinite(z)&np.logical_and.reduce([np.isfinite(y) for y in hs.values()])
        path={}
        for label,tsel in {"low":z < -PRIMARY[2],"high":z > PRIMARY[2],"reference":np.isfinite(z)}.items():
            m=common&tsel
            path[label]={str(h):stats(y[m],groups[m]) for h,y in hs.items()}
        z_good=z[np.isfinite(z)]
        ze=np.linspace(-8,8,81)
        ye=np.linspace(-200,200,81)
        y60=hs[60]
        yh={}
        for name,mask in {"low":z < -PRIMARY[2],"high":z > PRIMARY[2],"reference":np.isfinite(z)}.items():
            values=y60[mask&np.isfinite(y60)]
            yh[name]={"counts":np.histogram(values,ye)[0].tolist(),"total":len(values)}
        results[f"{ph}/{sym}"]={"matrix":frame,"common_support_paths":path,
            "z_hist":{"edges":ze.tolist(),"counts":np.histogram(z_good,ze)[0].tolist(),"total":len(z_good)},
            "future_h60_hist":{"edges":ye.tolist(),**yh}}
    return results


def primary_test(parts):
    parts=sorted(parts,key=lambda p:(p["day"],p["asset"]))
    report={}
    for sym in ("BTC","ETH","SOL","pooled"):
        keep=[x for x in parts if sym=="pooled" or x["asset"]==sym]
        y,g,pl,pg,reference,episodes=[],[],[],[],[],[]
        for a in keep:
            z=a["z"]
            f=a["y60"]
            ii=a["groups"]
            raw=(np.abs(z)>PRIMARY[2])&np.isfinite(f)
            alt=-np.sign(z)
            y.extend((alt*f)[raw]); g.extend(ii[raw])
            nonevent=np.isfinite(f)&np.isfinite(z)
            reference.extend(f[nonevent])
            lag=BLOCK//PRIMARY[0]
            cand=np.flatnonzero(raw)
            placed=cand[cand+lag<len(f)]
            placed=placed[np.isfinite(f[placed+lag])]
            pl.extend(alt[placed]*(f[placed]-f[placed+lag]));pg.extend(ii[placed])
            dt=int(date.fromisoformat(a["day"]).toordinal())*DAY
            episodes.extend(a["t"][raw]+dt)
        episodes=sorted(set(episodes));n=0;until=-1
        for second in episodes:
            if second>=until:
                n+=1;until=second+PRIMARY[-1]*60
        ds=sorted({x["day"] for x in keep})
        ret=np.array(y,dtype=float)
        mr=stats(ret,np.array(g,dtype=int))
        ct=stats(-ret,np.array(g,dtype=int))
        eligible=len(ds)>=MIN_REP_DAYS and mr.get("six_hour_blocks",0)>=MIN_BLOCKS and n>=MIN_EPISODES
        report[sym]={"days":ds,"disjoint_episodes_greedy":n,"h1_reversal":mr,"h2_continuation":ct,
                     "h1_minus_shifted_placebo":stats(np.array(pl),np.array(pg)),
                     "unconditional_long_mid":stats(np.array(reference)),
                     "qualified":eligible,
                     "cost_comparison_only_pb":{"fees_only_taker_breakeven":1e4*((1+.008)/(1-.008)-1),
                         "note":"Not an execution simulation; H1/H2 signed returns include theoretical short-side contributions."}}
    return report


def discover(roots):
    chosen={}
    for root in roots:
        for q in sorted(root.glob("*-quotes.csv.gz")):
            key=q.name.removesuffix("-quotes.csv.gz")
            day=key[:10]
            date.fromisoformat(day)
            sym=key[11:] or "BTC"
            if sym not in ("BTC","ETH","SOL"):
                continue
            t=q.with_name(key+"-trades.csv.gz")
            chosen[day,sym]=(q,t if t.is_file() else None)
    return chosen


def run(roots):
    manifest={}; day_rows=[]; extras=[]; check=[]; sets=defaultdict(list); final=[]
    for (day,sym),(q,t) in sorted(discover(roots).items()):
        entry={}
        key=f"{day}/{sym}"
        try:
            entry["quotes_sha256"]=verified_md5(q)
            qd=pd.read_csv(q,usecols=["exchange","symbol","timestamp","local_timestamp",*COLS])
            expected=("XBT" if sym=="BTC" and day<"2026-07-10" else sym)+"/EUR"
            if set(qd.exchange)!={"kraken"} or set(qd.symbol)!={expected}:
                raise ValueError(f"{key}: exchange or symbol mismatch")
            td=None
            if t:
                try:
                    entry["trades_sha256"]=verified_md5(t)
                    tx=pd.read_csv(t,usecols=["exchange","symbol","id","timestamp","local_timestamp","side","price","amount"],dtype={"id":"float64"})
                    if set(tx.exchange)!={"kraken"} or set(tx.symbol)!={expected}:
                        raise ValueError(f"{key}: trade symbol mismatch")
                    td=tx
                except ValueError as exc:
                    entry["trade_quality_error"]=str(exc)
            data, meta=asset_day(qd,td,day)
            a,b,c,x=scan(data,sym,day)
            day_rows.extend(a);extras.extend(b);check.extend(c)
            sets[phase(day),sym].append(x)
            sets[phase(day),"pooled"].append(x)
            if phase(day)=="test":
                final.append(dict(x,day=day,asset=sym))
            entry.update(meta)
        except ValueError as exc:
            entry["quality_error"]=str(exc)
        manifest[key]=entry
        print(f"{day} {sym} {entry.get('valid_seconds','REJECTED')}",flush=True)
    file=Path(__file__)
    with file.open("rb") as f: digest=file_digest(f,"sha256").hexdigest()
    git=subprocess.run(["git","-C",str(file.resolve().parents[2]),"rev-parse","HEAD"],text=True,capture_output=True,check=True)
    return {"protocol":"DQT-v1-event-study","code_sha256":digest,"base_commit":git.stdout.strip(),
            "params":{"primary":PRIMARY,"frequencies":FREQ,"lookbacks_min":LOOKBACK_MIN,"k":K,"horizons_min":HORIZON_MIN,
                     "quote_age_s":Q_AGE,"max_bbo_silence_s":MAX_OBS_GAP,"bootstrap_block_s":BLOCK,"bootstrap_reps":BOOT,
                     "student_df":5,"seed":SEED,"qualification_min_dates":MIN_REP_DAYS,"qualification_min_blocks":MIN_BLOCKS,
                     "qualification_min_episodes":MIN_EPISODES,"calendar_breaks":["2026-09-01","2026-11-01","2026-12-01"]},
            "source":"Tardis public first-of-month archive, Kraken Spot EUR; no VPS or fabricated ticks",
            "source_manifest":manifest,"calibration_and_selection":check,"day_events":day_rows,"single_feature_strata":extras,
            "matrix_and_paths":phase_matrices(sets),"test_primary":primary_test(final)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",nargs="+",required=True,type=Path)
    parser.add_argument("--out",required=True,type=Path)
    args=parser.parse_args()
    args.out.parent.mkdir(parents=True,exist_ok=True)
    report=run(args.data)
    args.out.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    print(f"saved {args.out}",flush=True)


if __name__=="__main__":
    main()
