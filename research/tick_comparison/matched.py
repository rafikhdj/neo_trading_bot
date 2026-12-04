#!/usr/bin/env python3
"""Matched BTC/EUR old rule pilot: same trade-derived signal schedule, paired exits."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR
import hashlib
import importlib.util
import json
from pathlib import Path
import re
from typing import Optional

import numpy as np
import pandas as pd

BAR=5*60*1_000_000  # all clocks are microseconds
FEE=D("0.008")
SLIP=D("0.001")
PRICE_TICK=D("0.1")
QTY_TICK=D("0.00000001")
MIN_QTY=D("0.00006")
MIN_EUR=D("0.45")
FUNDS=D("1000")
ALLOCATION=D("0.10")
EXPERIMENTS={
    "moving_average":{"short_window":10,"long_window":30},
    "rsi":{"period":14,"oversold":30.0,"overbought":70.0},
    "momentum":{"lookback":12},
    "session_breakout":{},
    "bollinger_range":{},
}


def hashfile(path, algorithm):
    h=hashlib.new(algorithm)
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(2**20), b''):
            h.update(chunk)
    return h.hexdigest()


def read_source(path):
    etag=re.findall(r'^etag:\s*"([0-9a-f]{32})"\s*$',path.with_suffix(path.suffix+'.headers').read_text(),flags=re.M|re.I)
    md5=hashfile(path,'md5')
    if not etag or set(x.lower() for x in etag)!={md5}:
        raise ValueError(f"{path.name}: provider MD5 verification failed")
    d=pd.read_csv(path)
    if set(d.symbol)!={'BTC/EUR'} or set(d.exchange)!={'kraken'} or not d.local_timestamp.is_monotonic_increasing or not (d.timestamp<=d.local_timestamp).all():
        raise ValueError(f"{path.name}: invalid exchange, pair or source clocks")
    return d,hashfile(path,'sha256')


def bars_from_signed_trades(trades,epoch):
    if not trades.id.is_unique or not trades.side.isin(["buy","sell"]).all() or not (trades[["price","amount"]]>0).all().all():
        raise ValueError("invalid trade ID, price, quantity or side")
    t=trades.copy()
    t["bucket"]=(t.timestamp-epoch)//BAR
    t["recv_bucket"]=(t.local_timestamp-epoch)//BAR
    member=t.bucket.between(0,287)
    # A print available only at/after the closing boundary cannot revise the already made decision.
    d=t.loc[member & (t.recv_bucket==t.bucket)].sort_values(["timestamp","local_timestamp","id"],kind="stable")
    by=d.groupby("bucket")
    bars=by.agg(open=("price","first"),high=("price","max"),low=("price","min"),
                close=("price","last"),volume=("amount","sum"),events=("id","count"),
                first_event=("timestamp","first"),first_receive=("local_timestamp","first"))
    bars=bars.reindex(range(288))
    bars["timestamp"]=pd.to_datetime(epoch+BAR*bars.index,unit='us',utc=True)
    ids=t.id.diff()
    anomalies=t.loc[ids.notna()&(ids!=1),"recv_bucket"].astype(int)
    info={
        "n_trades":len(t),"complete_trade_bars":int(bars.close.notna().sum()),
        "late_events_excluded":int((member & (t.recv_bucket!=t.bucket)).sum()),
        "id_discontinuities":int(len(anomalies)),
        "missing_id_count_indicative":int((ids-1).clip(lower=0).sum()),
        "suspect_bars_at_receipt":sorted({int(i) for i in anomalies if 0<=i<=287}),
    }
    return bars,info


def read_rule(repo,name):
    f=repo/"strategies"/f"{name}.py"
    spec=importlib.util.spec_from_file_location(name,f)
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m,hashfile(f,'sha256')


def intents(bars,rule,args,suspect):
    # Underlying research order intent is generated before and independent of either execution model.
    pos=None
    valid_from=0
    pair=[]
    for bar in range(287):
        decision=bar+1
        if pd.isna(bars.loc[bar,'close']) or bar in suspect:
            valid_from=bar+1
            if pos is not None:
                pair.append((pos,decision,"quality_exit"))
                pos=None
            continue
        if decision==287:
            if pos is not None:
                pair.append((pos,decision,"end_of_sample"))
            break
        if bar+1-valid_from<rule.WARMUP:
            continue
        sig=rule.strategy(bars.iloc[valid_from:bar+1],**args)
        if sig==1 and pos is None:
            pos=decision
        elif sig==-1 and pos is not None:
            pair.append((pos,decision,"rule_exit"))
            pos=None
    return pair


@dataclass(frozen=True)
class Quote:
    bid: float
    ask: float
    bid_qty: float
    ask_qty: float
    delay_us: int


class Quotes:
    def __init__(self,q):
        self.recv=q.local_timestamp.to_numpy(dtype=np.int64)
        self.values=q[['bid_price','ask_price','bid_amount','ask_amount']].to_numpy(dtype=float)
        self.valid=(np.isfinite(self.values).all(axis=1) & (self.values>0).all(axis=1)
                    & (self.values[:,0]<self.values[:,1]))
        self.invalid=int((~self.valid).sum())

    def at(self,time):
        lo,hi=np.searchsorted(self.recv,[time+1_000_000,time+5_000_001])
        for i in range(lo,hi):
            if self.valid[i]:
                return (Quote(*self.values[i],int(self.recv[i]-time)),None)
        return (None,"invalid_bbo_window" if lo<hi else "bbo_not_observed_1_to_5s")


def round_step(x,step,mode):
    return (x/step).to_integral_value(rounding=mode)*step


def fill_round_trip(cash,p0,p1,fee=FEE,slip=SLIP):
    p0,p1=D(str(p0)),D(str(p1))
    paid=round_step(p0*(1+slip),PRICE_TICK,ROUND_CEILING)
    got=round_step(p1*(1-slip),PRICE_TICK,ROUND_FLOOR)
    q=round_step(cash*ALLOCATION/(paid*(1+fee)),QTY_TICK,ROUND_FLOOR)
    if q<MIN_QTY or min(paid,got)*q<MIN_EUR:
        return None
    fees=q*(paid+got)*fee
    pnl=q*(got-paid)-fees
    return {"quantity":q,"pnl":pnl,"fees":fees,"cost":q*paid*(1+fee),
            "net_bps":pnl/(q*paid*(1+fee))*10000,
            "gross_bps":(p1/p0-1)*10000,
            "no_comm_bps":(got/paid-1)*10000}


def fstr(s):
    return float(s) if isinstance(s,D) else s


def paired_run(bars,quotes,pairs,epoch):
    balances={s:FUNDS for s in ("candle","observed_bbo","same_time_mid")}
    misses=Counter()
    rows=[]
    for a,b,tag in pairs:
        assert 0<a<b<288
        qa,ra=quotes.at(epoch+a*BAR)
        qb,rb=quotes.at(epoch+b*BAR)
        a_bar,b_bar=bars.iloc[a],bars.iloc[b]
        if ra or rb or pd.isna(a_bar.open) or pd.isna(b_bar.open):
            if ra: misses["entry_"+ra]+=1
            if rb: misses["exit_"+rb]+=1
            if pd.isna(a_bar.open): misses["entry_no_candle_open"]+=1
            if pd.isna(b_bar.open): misses["exit_no_candle_open"]+=1
            continue
        raw={"candle":(a_bar.open,b_bar.open),"observed_bbo":(qa.ask,qb.bid),
             "same_time_mid":((qa.ask+qa.bid)/2,(qb.ask+qb.bid)/2)}
        fills={f:fill_round_trip(balances[f],*raw[f]) for f in balances}
        if None in fills.values():
            misses["market_minimum"]+=1
            continue
        quantity=fills["observed_bbo"]["quantity"]
        if quantity>D(str(qa.ask_qty)) or quantity>D(str(qb.bid_qty)):
            if quantity>D(str(qa.ask_qty)): misses["entry_top_size_insufficient"]+=1
            if quantity>D(str(qb.bid_qty)): misses["exit_top_size_insufficient"]+=1
            continue
        for f in balances:
            balances[f]+=fills[f]["pnl"]
        row={"entry_bucket":a,"exit_bucket":b,"exit_reason":tag,
            "entry_bbo_delay_ms":qa.delay_us/1000,"exit_bbo_delay_ms":qb.delay_us/1000,
            "entry_open_trade_event_delay_ms":(int(a_bar.first_event)-(epoch+a*BAR))/1000,
            "exit_open_trade_event_delay_ms":(int(b_bar.first_event)-(epoch+b*BAR))/1000}
        for f in balances:
            for k,v in fills[f].items(): row[f"{f}_{k}"]=fstr(v)
        rows.append(row)
    return rows,{"intended":len(pairs),"paired":len(rows),"unpaired":len(pairs)-len(rows),
                 "unpaired_reason_counts_may_overlap":dict(sorted(misses.items())),
                 "closing_balance_per_leg":{k:float(v) for k,v in balances.items()}}


def aggregate(rows):
    if not rows:return None
    cols=("gross_bps","net_bps","no_comm_bps","pnl","fees")
    out={}
    for s in ("candle","observed_bbo","same_time_mid"):
        out[s]={k:float(np.mean([r[f"{s}_{k}"] for r in rows])) if k.endswith("bps")
                else float(sum(r[f"{s}_{k}"] for r in rows)) for k in cols}
    out["delta_bbo_minus_candle_net_bps"]=out["observed_bbo"]["net_bps"]-out["candle"]["net_bps"]
    out["delta_bbo_minus_same_time_mid_net_bps"]=out["observed_bbo"]["net_bps"]-out["same_time_mid"]["net_bps"]
    for k in ("entry_bbo_delay_ms","exit_bbo_delay_ms","entry_open_trade_event_delay_ms","exit_open_trade_event_delay_ms"):
        out[k+"_median"]=float(np.median([r[k] for r in rows]))
    return out


def prepare(root,repo):
    status={}
    for f in sorted((repo/'strategies').glob('[a-z]*.py')):
        if f.stem not in EXPERIMENTS:
            module,_=read_rule(repo,f.stem)
            status[f.stem]={
                "reason":"Warm-up exceeds any of the five isolated one-day paired tick samples",
                "warmup_bars":module.WARMUP,"warmup_hours":module.WARMUP*5/60}
    mods={n:read_rule(repo,n) for n in EXPERIMENTS}
    files=sorted(root.glob("*-trades.csv.gz"))
    if not files:raise ValueError("No matching paired data")
    groups=[]
    for p in files:
        date=p.name.removesuffix("-trades.csv.gz")
        epoch=int(pd.Timestamp(date,tz="UTC").value)//1000
        t,th=read_source(p)
        q,qh=read_source(root/f"{date}-quotes.csv.gz")
        for a in (t,q):
            if not ((a.timestamp>=epoch)&(a.timestamp<epoch+86400*1_000_000)).all():
                raise ValueError(f"{date}: source file contains timestamp outside its UTC day")
        bars,qual=bars_from_signed_trades(t,epoch)
        quotes=Quotes(q)
        qual.update(n_quotes=len(q),invalid_quotes=quotes.invalid,source_sha256={"trades":th,"quotes":qh},
                    max_quote_silence_s=float(q.local_timestamp.diff().max()/1e6))
        groups.append((date,epoch,bars,quotes,qual))
    return groups,mods,status


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("data",type=Path);cli.add_argument("repo",type=Path);cli.add_argument("output",type=Path)
    p=cli.parse_args()
    groups,mods,not_run=prepare(p.data,p.repo)
    p.output.mkdir(parents=True,exist_ok=True)
    all_rows=[]
    report={
        "symbol":"BTC/EUR","study_kind":"selected paired fills, not an independent deployable strategy result",
        "sample_dates":[g[0] for g in groups],"initial_cash_eur_per_day_per_leg":float(FUNDS),
        "quote_delay_window_seconds":[1,5],"fee_per_side":float(FEE),"slippage_per_side":float(SLIP),
        "allocation_cash_including_fee":float(ALLOCATION),"bar_minutes":5,
        "decisions_close_causal":"trade exchange timestamp buckets; late arrivals excluded before signal; one shared signal track",
        "candle_leg":"next bar's first eligible trade price, not a contemporaneous quote; no synthetic spread",
        "bbo_leg":"first structurally valid BBO received at least 1s and no later than 5s after signal, verify size at top only",
        "pairing_rule":"omit round trips ex post if either quote unavailable, insufficient or either candle empty; paired P&L is descriptive only",
        "forced_exit":"last available simulated 5-minute decision at 23:55 UTC; flat per disconnected UTC date",
        "not_run":not_run,
        "data_quality":{g[0]:g[4] for g in groups},
        "strategy_source_sha256":{n:v[1] for n,v in mods.items()},
        "passes":{},
    }
    for variant in ("standard","reset_history_on_id_gap"):
        report["passes"][variant]={}
        for name,(m,_) in mods.items():
            bucket=[]
            per_date={}
            for date,epoch,bars,qs,q in groups:
                suspects=set(q["suspect_bars_at_receipt"]) if variant!="standard" else set()
                d=intents(bars,m,EXPERIMENTS[name],suspects)
                rows,stats=paired_run(bars,qs,d,epoch)
                per_date[date]=stats|{"metrics":aggregate(rows)}
                bucket+=rows
                all_rows.extend(dict(variant=variant,strategy=name,date=date,**r) for r in rows)
            reasons=Counter()
            for v in per_date.values():reasons.update(v["unpaired_reason_counts_may_overlap"])
            report["passes"][variant][name]={
                "params":EXPERIMENTS[name],"warmup_bars":m.WARMUP,"intended":sum(v["intended"] for v in per_date.values()),
                "paired":len(bucket),"unpaired":sum(v["unpaired"] for v in per_date.values()),"unpaired_reasons":dict(reasons),
                "discretionary_final_exits_among_pairs":sum(r["exit_reason"]=="end_of_sample" for r in bucket),
                "metrics":aggregate(bucket),"per_date":per_date}
    report["pilot_code_sha256"]=hashfile(Path(__file__),'sha256')
    (p.output/"report.json").write_text(json.dumps(report,indent=2,sort_keys=True,allow_nan=False)+"\n")
    with (p.output/"round-trips.csv").open("w",newline="") as file:
        if all_rows:
            w=csv.DictWriter(file,list(all_rows[0]))
            w.writeheader();w.writerows(all_rows)
    for name in EXPERIMENTS:
        v=report["passes"]["standard"][name]
        print(name,v["paired"],"/",v["intended"],v["unpaired_reasons"],
              None if v["metrics"] is None else tuple(round(v["metrics"][s]["net_bps"],3)
                     for s in ("candle","observed_bbo","same_time_mid")))


if __name__=="__main__":
    main()
