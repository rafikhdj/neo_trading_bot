"""Resumable display-only trade index and OHLCV aggregation.

This index is a projection of sealed normalized Kraken trades, never an input
to strategy execution or native-event distributions. Raw files stay intact.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3

SCHEMA = 1
INTERVALS = (1, 5, 15, 30, 60, 300, 900, 1800, 3600, 14400, 86400, 604800, 2592000)
MARKERS = (b'"kind":"trade"', b'"kind":"disconnected"', b'"kind":"trade_sequence_anomaly"')
# Sink writes compact JSON. Search exact field tokens, then decode only candidate
# rows; wire messages encode nested quotation marks, not literal field tokens.


def index_path(root, directory=None):
    directory = Path(directory or os.environ.get(
        "NEO_RESEARCH_LAB_INDEX_DIR", Path.home()/".cache/neo-research-lab"))
    key = hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:24]
    return directory / f"trades-v{SCHEMA}-{key}.sqlite"


def candidates(file):
    """Streaming filter, bounded memory, consumes full gzip for CRC validation."""
    tail = b""
    while True:
        block = file.read(4 * 1024 * 1024)
        if not block:
            data, tail = tail, b""
        else:
            data = tail + block
            cut = data.rfind(b"\n")
            if cut < 0:
                tail = data
                if len(tail) > 16 * 1024 * 1024:
                    raise ValueError("archive line too large")
                continue
            data, tail = data[:cut+1], data[cut+1:]
        positions = [data.find(m) for m in MARKERS]
        while any(p >= 0 for p in positions):
            pos = min(p for p in positions if p >= 0)
            a = data.rfind(b"\n", 0, pos) + 1
            b = data.find(b"\n", pos)
            if b < 0:
                b = len(data)
            yield json.loads(data[a:b])
            positions = [data.find(m, b+1) if 0 <= p <= b else p
                         for m, p in zip(MARKERS, positions)]
        if not block:
            break


def _scan_chunk(chunk):
    rows, gaps = [], 0
    with gzip.open(chunk.path, "rb") as f:
        for d in candidates(f):
            ns = d.get("recv_ns")
            if d.get("schema") != 1 or d.get("boot") != chunk.boot or type(ns) is not int or ns <= 0:
                raise ValueError("invalid indexed envelope")
            if d["kind"] != "trade":
                gaps += 1
                continue
            p, q = float(d["price"]), float(d["qty"])
            pair, side, tid = d.get("symbol"), d.get("taker_side"), d.get("trade_id")
            if (pair not in ("BTC/EUR","ETH/EUR","SOL/EUR") or side not in ("buy","sell")
                or type(tid) is not int or not math.isfinite(p) or not math.isfinite(q)
                or p <= 0 or q <= 0):
                raise ValueError("invalid normalized trade")
            rows.append((pair,ns,tid,p,q,side))
    return rows, gaps


def build(root, directory=None, progress=None):
    from dashboard.research_lab_data import _chunks
    root = Path(root).resolve()
    path = index_path(root, directory)
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    path.chmod(0o600)
    try:
        conn.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS chunks
          (path TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, status TEXT, gaps INTEGER);
        CREATE TABLE IF NOT EXISTS trades
          (path TEXT, pair TEXT, ns INTEGER, trade_id INTEGER, price REAL, qty REAL, side TEXT);
        CREATE INDEX IF NOT EXISTS trades_pair_ns ON trades(pair,ns);
        CREATE INDEX IF NOT EXISTS trades_chunk ON trades(path);
        """)
        chunks = [c for c in _chunks(root) if not c.partial]
        known = {r[0]:r[1:] for r in conn.execute("SELECT path,size,mtime,status FROM chunks")}
        for i,c in enumerate(chunks, 1):
            key = str(c.path.relative_to(root))
            if known.get(key) == (c.n,c.mtime_ns,"ok"):
                continue
            try:
                rows, gaps = _scan_chunk(c)
                if (c.path.stat().st_size,c.path.stat().st_mtime_ns) != (c.n,c.mtime_ns):
                    raise ValueError("archive changed while indexing")
                status = "ok"
            except (OSError, EOFError, ValueError, UnicodeError, KeyError, TypeError):
                rows, gaps, status = [], 0, "invalid"
            with conn:
                conn.execute("DELETE FROM trades WHERE path=?", (key,))
                conn.executemany("INSERT INTO trades VALUES (?,?,?,?,?,?,?)", ((key,*r) for r in rows))
                conn.execute("INSERT OR REPLACE INTO chunks VALUES (?,?,?,?,?)",
                             (key,c.n,c.mtime_ns,status,gaps))
            if progress and (i%100==0 or i==len(chunks)):
                progress(i,len(chunks))
        return path
    finally:
        conn.close()


def candles(root, chunks, pair, start, end, limit, requested, directory=None, *, trade_ticks=False):
    """Aggregate every indexed print in [start,end), not the display sample."""
    from dashboard.research_lab_data import SLOT_MS, _gap, _iso, _missing_slots
    root=Path(root).resolve()
    if start >= end:
        raise ValueError("choose a positive interval")
    if not 1 <= limit <= 5000:
        raise ValueError("limit must be between 1 and 5000")
    interval = 0 if requested in (None,"auto") else int(requested)
    if interval and interval not in INTERVALS:
        raise ValueError("unsupported candle interval")
    needed = math.ceil((end-start)/1000/max(1,limit-1))
    interval = next((v for v in INTERVALS if v>=max(needed,interval)),max(needed,interval))
    step = interval*1000
    selected=[c for c in chunks if c.t<end and c.t+SLOT_MS>start]
    sealed=[c for c in selected if not c.partial]
    path=index_path(root,directory)
    known={}
    buckets={}
    samples={}
    small=[]
    sample_bins=max(1,limit//4)
    seen=set()
    duplicate=0
    if path.exists():
        conn=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)
        try:
            known={r[0]:r[1:] for r in conn.execute("SELECT path,size,mtime,status,gaps FROM chunks")}
            valid={str(c.path.relative_to(root)) for c in sealed
                   if known.get(str(c.path.relative_to(root)),())[:3]==(c.n,c.mtime_ns,"ok")}
            for key,ns,tid,p,q,side in conn.execute(
                "SELECT path,ns,trade_id,price,qty,side FROM trades WHERE pair=? AND ns>=? AND ns<? ORDER BY ns,trade_id,path",
                (pair,start*1_000_000,end*1_000_000)):
                if key not in valid:
                    continue
                if tid in seen:
                    duplicate+=1
                    continue
                seen.add(tid)
                if trade_ticks:
                    point={"t":ns//1_000_000,"recv_ns":str(ns),"trade_id":str(tid),
                           "kind":"trade","trade_price":p,"volume":q,
                           "buy_volume":q if side=="buy" else 0.0,
                           "sell_volume":q if side=="sell" else 0.0,"taker_side":side}
                    if len(seen)<=limit:
                        small.append(point)
                    elif small:
                        small.clear()
                    bucket=min(sample_bins-1,(ns-start*1_000_000)*sample_bins//((end-start)*1_000_000))
                    row=samples.setdefault(bucket,[point,point,point,point])
                    if p<row[1]["trade_price"]: row[1]=point
                    if p>row[2]["trade_price"]: row[2]=point
                    row[3]=point
                    continue
                t=(ns//1_000_000//step)*step
                if t not in buckets:
                    buckets[t]={"t":max(t,start),"kind":"candle","open":p,"high":p,"low":p,"close":p,
                                "volume":0.0,"buy_volume":0.0,"sell_volume":0.0,"trades":0,
                                "first_trade_ns":ns,"last_trade_ns":ns,"interval_seconds":interval}
                x=buckets[t]
                x["high"]=max(x["high"],p)
                x["low"]=min(x["low"],p)
                x["close"]=p
                x["trade_price"]=p
                x["last_trade_ns"]=ns
                x["volume"]+=q
                x[side+"_volume"]+=q
                x["trades"]+=1
        finally:
            conn.close()
    else:
        valid=set()
    # Restrict slot enumeration to the actual archive extent, including edge gaps.
    gaps=[]
    if selected:
        a=max(start,min(c.t for c in selected)); b=min(end,max(c.t+SLOT_MS for c in selected))
        if start<a: gaps.append(_gap(start,a,"no_sealed_chunk"))
        gaps+=_missing_slots(a,b,selected)
        if b<end: gaps.append(_gap(b,end,"no_sealed_chunk"))
    else:
        gaps.append(_gap(start,end,"no_sealed_chunk"))
    not_ready=[c for c in sealed if str(c.path.relative_to(root)) not in valid]
    # Group contiguous not-indexed fragments; don't misreport as missing exchange data.
    for t in sorted(set(c.t for c in not_ready)):
        a,b=max(start,t),min(end,t+SLOT_MS)
        if gaps and gaps[-1]["reason"]=="index_pending" and gaps[-1]["end_ms"]==a:
            gaps[-1]=_gap(gaps[-1]["start_ms"],b,"index_pending")
        else: gaps.append(_gap(a,b,"index_pending"))
    markers=sum(known[k][3] for k in valid)
    if trade_ticks:
        if len(seen)<=limit:
            pts=small
        else:
            distinct={p["trade_id"]:p for row in samples.values() for p in row}
            pts=sorted(distinct.values(),key=lambda p:(int(p["recv_ns"]),int(p["trade_id"])))
            if len(pts)>limit:
                pts=[pts[i*(len(pts)-1)//max(1,limit-1)] for i in range(limit)]
    else:
        pts=[buckets[t] for t in sorted(buckets)]
    quality={"status":"partial" if gaps or markers or duplicate else "available" if pts else "no_data",
             "start":_iso(start),"end":_iso(end),"indexed_chunks":len(valid),
             "sealed_chunks":len(sealed),"index_pending":len(not_ready),"counts":{"trades":len(seen),
             "recorded_interruptions_or_trade_anomalies":markers,"duplicate_trade_ids":duplicate},
             "gaps":sorted(gaps,key=lambda g:g["start_ms"]),"checksum":{"status":"recorder_only"},
             "points_returned":len(pts),"display_only":True,
             "notes":["OHLCV des transactions normalisées enregistrées, heure de réception. Aucun remplissage des trous.",
                      "Index d'affichage : CRC gzip vérifié, carnet et continuité non réaudités. Ne pas utiliser pour les backtests."]}
    if trade_ticks:
        quality.update(trade_sample=True,downsampled=len(pts)<len(seen))
        quality["notes"][0]="Transactions individuelles réellement enregistrées, échantillonnées par intervalle temporel (première, plus basse, plus haute, dernière). Volumes des seuls points affichés. Pas de carnet ni de distribution native."
        return {"points":pts,"quality":quality,"mode":"trade_ticks"}
    return {"points":pts,"quality":quality,"interval_seconds":interval,"mode":"candles"}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,required=True)
    parser.add_argument("--index-dir",type=Path)
    args=parser.parse_args()
    print(build(args.root,args.index_dir,lambda n,total:print(f"{n}/{total}",flush=True)),flush=True)


if __name__=="__main__":
    main()
