from __future__ import annotations

"""Read-only bounded views of Neo's sealed Kraken public market-data archive."""

from collections import Counter, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import gzip
import json
import math
import os
from pathlib import Path
import re
from statistics import median
from threading import RLock

from market_data.kraken.microstructure.collect import Book, PAIRS, parse
from market_data.kraken.microstructure.replay_full import NAME

UTC = timezone.utc
SLOT_MS = 300_000
MAX_WINDOW_MS = 3_600_000
DEFAULT_WINDOW_MS = 600_000
DEFAULT_LIMIT = 1200
MAX_LIMIT = 5000
MAX_RAW_ROWS = 900_000
MAX_NATIVE_POINTS = 140_000
MAX_COMPRESSED_BYTES = 48_000_000
ID = re.compile(r"^[A-Za-z0-9_-]{1,48}$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
UNITS = {
    "trade_price": "quote", "bid": "quote", "ask": "quote", "mid": "quote",
    "microprice": "quote", "volume": "base", "buy_volume": "base",
    "sell_volume": "base", "cvd": "base", "depth": "base_top10_each_side",
    "log_return": "decimal_log", "spread": "basis_points", "obi": "fraction",
    "tfi": "fraction", "volatility": "decimal_realized_30s",
    "intensity": "trades_per_second", "duration": "seconds",
}


@dataclass(frozen=True)
class ArchiveSource:
    label: str
    path: Path
    pairs: tuple[str, ...] = PAIRS


@dataclass(frozen=True)
class Chunk:
    path: Path
    t: int
    boot: str
    ordinal: int
    partial: bool
    n: int
    mtime_ns: int


def _ms(value: datetime) -> int:
    delta = value - datetime(1970, 1, 1, tzinfo=UTC)
    return delta.days * 86_400_000 + delta.seconds * 1000 + delta.microseconds // 1000


def _iso(ms: int | None):
    return None if ms is None else datetime.fromtimestamp(ms / 1000, UTC).isoformat().replace("+00:00", "Z")


def _parse_utc(value: str) -> int:
    try:
        if DAY.fullmatch(value):
            return _ms(datetime.fromisoformat(value).replace(tzinfo=UTC))
        v = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if v.tzinfo is None:
            raise ValueError
        return _ms(v.astimezone(UTC))
    except (ValueError, OverflowError, TypeError) as e:
        raise ValueError("use an ISO timestamp with timezone, or YYYY-MM-DD") from e


def _configured_sources():
    raw=os.environ.get("NEO_RESEARCH_LAB_SOURCES")
    if raw:
        values=json.loads(raw)
        if not isinstance(values, dict):
            raise ValueError("NEO_RESEARCH_LAB_SOURCES must be an object")
        result=dict(values)
    else:
        result={"kraken_vps": ("Kraken • collecteur VPS", Path("/var/lib/neo-kraken-micro"))}
    sample=os.environ.get("NEO_RESEARCH_LAB_SAMPLE_DIR")
    if sample and "kraken_sample" not in result:
        result["kraken_sample"]=("Kraken • court échantillon vérifié", Path(sample))
    return result


def _source_record(value):
    if isinstance(value, ArchiveSource):
        return value
    if isinstance(value, (str, Path)):
        return ArchiveSource("Archive Kraken", Path(value))
    if isinstance(value, tuple) and len(value) == 2:
        return ArchiveSource(str(value[0]), Path(value[1]))
    if isinstance(value, dict):
        pairs=tuple(value.get("pairs", PAIRS))
        if not pairs or len(set(pairs))!=len(pairs) or any(p not in PAIRS for p in pairs):
            raise ValueError("unrecognized configured Kraken pairs")
        return ArchiveSource(str(value["label"]), Path(value["path"]), pairs)
    raise ValueError("invalid configured archive source")


def _chunks(path):
    if not path.is_dir():
        return []
    root=path.resolve()
    rows=[]
    for df in root.iterdir():
        if not DAY.fullmatch(df.name) or not df.is_dir() or df.is_symlink():
            continue
        try:
            day=_parse_utc(df.name)
        except ValueError:
            continue
        for p in df.iterdir():
            if p.is_symlink() or not p.is_file():
                continue
            partial=p.name.endswith(".partial")
            name=p.name.removesuffix(".partial")
            mm=NAME.fullmatch(name)
            if mm is None:
                continue
            hhmm=name[:4]
            h,m=int(hhmm[:2]),int(hhmm[2:])
            if h>23 or m>=60 or m%5:
                continue
            try:
                st=p.stat()
            except FileNotFoundError:
                continue
            rows.append(Chunk(p,day+(60*h+m)*60_000,mm[1],int(mm[2]),partial,st.st_size,st.st_mtime_ns))
    return sorted(rows,key=lambda x:(x.t,x.boot,x.ordinal,x.partial))


def _n(value):
    try:
        x=float(value)
        if math.isfinite(x):
            return x
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def _choose_sample(points, limit):
    if len(points)<=limit:
        return list(points)
    if limit==1:
        return [points[-1]]
    # Keep both ends. Preserve a visible segment transition whenever budget permits.
    keep={0,len(points)-1}
    for i in range(1,len(points)):
        if points[i]["segment"]!=points[i-1]["segment"] and len(keep)+2<=limit:
            keep.update((i-1,i))
    if len(keep)<limit:
        candidates=[i for i in range(len(points)) if i not in keep]
        n=limit-len(keep)
        keep.update(candidates[(j*len(candidates))//n] for j in range(n))
    return [points[i] for i in sorted(keep)]


class ResearchLabData:
    def __init__(self, sources=None, flow_window_seconds=None):
        self.flow_window_seconds=int(flow_window_seconds if flow_window_seconds is not None else os.environ.get("NEO_RESEARCH_LAB_FLOW_SECONDS","60"))
        if not 5<=self.flow_window_seconds<=300:
            raise ValueError("flow window must be between 5 and 300 seconds")
        data=_configured_sources() if sources is None else sources
        self.sources={}
        for key,val in data.items():
            if not isinstance(key,str) or not ID.fullmatch(key):
                raise ValueError("invalid configured source identifier")
            self.sources[key]=_source_record(val)
        self._lock=RLock()
        self._cache=None

    def inventory(self):
        rows=[]
        for key,source in self.sources.items():
            try:
                manifest=_chunks(source.path)
                exists=source.path.is_dir()
                sealed=[x for x in manifest if not x.partial]
                status="available" if sealed else "no_data" if exists else "unavailable"
            except OSError:
                manifest, sealed,status=[],[],"unavailable"
            start=min((x.t for x in sealed),default=None)
            end=max((x.t+SLOT_MS for x in sealed),default=None)
            rows.append({
                "id":key,"label":source.label,"pairs":list(source.pairs),"status":status,
                "days":sorted({_iso(x.t)[:10] for x in manifest},reverse=True),
                "start":_iso(start),"end":_iso(end),"sealed_chunks":len(sealed),
                "partial_chunks":sum(x.partial for x in manifest),
                "data_kind":"kraken_public_archive",
            })
        return {"sources":rows}

    def _select(self, params):
        inv=self.inventory()["sources"]
        default=next((x for x in inv if x["status"]=="available"),inv[0] if inv else None)
        requested=params.get("source") or (default["id"] if default else None)
        if not requested:
            return None,None
        if requested not in self.sources:
            raise ValueError("unknown research source")
        pair=params.get("pair") or self.sources[requested].pairs[0]
        if pair not in self.sources[requested].pairs:
            raise ValueError("unknown pair for research source")
        return requested,pair

    def _window(self,params):
        key,pair=self._select(params)
        if key is None:
            return key,pair,None,None,[]
        try:
            entries=_chunks(self.sources[key].path)
        except OSError:
            entries=[]
        sealed=[x for x in entries if not x.partial]
        end=_parse_utc(params["end"]) if params.get("end") else (
            _parse_utc(params["start"])+DEFAULT_WINDOW_MS if params.get("start") else
            max((x.t+SLOT_MS for x in sealed),default=None))
        start=_parse_utc(params["start"]) if params.get("start") else (
            end-DEFAULT_WINDOW_MS if end is not None else None)
        if start is not None and end is not None and (start>=end or end-start>MAX_WINDOW_MS):
            raise ValueError("choose a positive interval of at most 60 minutes")
        return key,pair,start,end,entries

    def candles(self, params):
        return self._indexed_trades(params, trade_ticks=False)

    def trade_ticks(self, params):
        return self._indexed_trades(params, trade_ticks=True)

    def _indexed_trades(self, params, *, trade_ticks):
        from dashboard.research_lab_candles import candles
        key,pair=self._select(params)
        if key is None:
            raise ValueError("unknown research source")
        root=self.sources[key].path
        entries=_chunks(root)
        sealed=[c for c in entries if not c.partial]
        if not sealed:
            return {"points":[],"quality":{"status":"no_data"},"mode":"trade_ticks" if trade_ticks else "candles"}
        start=_parse_utc(params["start"]) if params.get("start") else min(c.t for c in sealed)
        end=_parse_utc(params["end"]) if params.get("end") else max(c.t+SLOT_MS for c in sealed)
        return candles(root, entries, pair, start, end, int(params.get("limit") or DEFAULT_LIMIT),
                       params.get("interval") if not trade_ticks else None, trade_ticks=trade_ticks) | {"source":key,"pair":pair}

    def explore(self, params):
        limit=int(params.get("limit") or DEFAULT_LIMIT)
        if not 1<=limit<=MAX_LIMIT:
            raise ValueError("limit must be between 1 and 5000")
        points,quality=self._native_view(params)
        picked=_choose_sample(points,limit)
        return {
            "source":quality["source"],"pair":quality["pair"],
            "start":quality["start"],"end":quality["end"],
            "points":picked,"quality":quality|{"points_returned":len(picked),"downsampled":len(points)>len(picked)},
            "units":dict(UNITS),"metric_windows":{"tfi_seconds":self.flow_window_seconds,
                                                  "intensity_seconds":self.flow_window_seconds,"volatility_seconds":30},
        }

    def quality(self, params):
        if params.get("day") and not (params.get("start") or params.get("end")):
            key,pair=self._select(params)
            start=_parse_utc(params["day"])
            if not DAY.fullmatch(params["day"]):
                raise ValueError("day must use YYYY-MM-DD")
            try:
                entries=_chunks(self.sources[key].path) if key else []
            except OSError:
                entries=[]
            end=start+86_400_000
            chunks=[x for x in entries if start<=x.t<end]
            settled={x.t for x in chunks if not x.partial}
            manifest={
                "source":key,"pair":pair,"start":_iso(start),"end":_iso(end),"day":params["day"],
                "status":"archive_manifest" if chunks else "no_data",
                "sealed_chunks":sum(not x.partial for x in chunks),
                "partial_chunks":sum(x.partial for x in chunks),
                "sealed_slots":len(settled),"expected_slots":288,
                "missing_archive_slots":288-len(settled),
                "gaps":_missing_slots(start,end,chunks),
                "checksum":{"status":"not_scanned"},
                "notes":["Inventory only: a sealed five-minute filename is not proof of tick coverage or checksum validation.",
                         "Inspect a shorter start/end interval to audit the native events."],
            }
            return manifest|{"quality":manifest}
        _,q=self._native_view(params)
        return q|{"quality":q}

    def distribution(self, params):
        metric=params.get("metric","log_return")
        if metric not in UNITS:
            raise ValueError("unknown distribution metric")
        size=int(params.get("window") or "250")
        if not 5<=size<=20000:
            raise ValueError("distribution window must be between 5 and 20000 native events")
        points,quality=self._native_view(params)
        anchor=int(params["event"]) if params.get("event") else (points[-1]["i"]+1 if points else 1)
        if points and not 1<=anchor<=points[-1]["i"]+1:
            raise ValueError("event is outside the native window")
        # Exactly N previous valid observations from this metric's native stream, within one segment.
        focal=next((p for p in points if p["i"]==anchor),None)
        prior=[p for p in points if p["i"]<anchor]
        current=focal["segment"] if focal else (prior[-1]["segment"] if prior else None)
        trade_metrics={"trade_price","volume","buy_volume","sell_volume","cvd","tfi","intensity","duration"}
        stream="trade" if metric in trade_metrics else "quote"
        def usable(p):
            return p.get(metric) is not None and (stream is None or p["kind"]==stream)
        prior=[p for p in prior if p["segment"]==current and usable(p)][-size:]
        values=sorted(p[metric] for p in prior)
        focus_value=focal[metric] if focal and usable(focal) else None
        if values:
            lo,hi=values[0],values[-1]
            if hi==lo:
                bins=[{"lo":lo,"hi":hi,"count":len(values)}]
            else:
                n=24
                width=(hi-lo)/n
                buckets=Counter(min(n-1,int((x-lo)/width)) for x in values)
                bins=[{"lo":lo+i*width,"hi":lo+(i+1)*width,"count":buckets[i]} for i in range(n)]
            n=len(values)
            mean=math.fsum(values)/n
            std=(math.fsum((v-mean)**2 for v in values)/(n-1))**.5 if n>1 else None
            def quantile(p):
                k=(n-1)*p
                loidx,hiidx=math.floor(k),math.ceil(k)
                return values[loidx]+(values[hiidx]-values[loidx])*(k-loidx)
            if focus_value is not None:
                rank=(sum(v<focus_value for v in values)+.5*sum(v==focus_value for v in values))/n
            else:
                rank=None
            data={"count":n,"mean":mean,"std":std,"median":median(values),"min":lo,"max":hi,"bins":bins,
                  "quantiles":{label:quantile(p) for label,p in (("p05",.05),("p25",.25),("p50",.5),("p75",.75),("p95",.95))},
                  "rank":rank,"percentile":100*rank if rank is not None else None,
                  "z_score":(focus_value-mean)/std if focus_value is not None and std else None}
        else:
            data={"count":0,"bins":[],"std":None,"rank":None,"percentile":None,"z_score":None,"quantiles":{}}
        return {"source":quality["source"],"pair":quality["pair"],"metric":metric,"unit":UNITS[metric],
                "anchor_i":anchor,"window":size,"observations":len(prior),"past_only":True,
                "native_stream":stream or "all","current_value":focus_value,
                "segment":current,"quality":quality,**data}

    def _native_view(self,params):
        key,pair,start,end,entries=self._window(params)
        live=(key is not None and self.sources[key].path.is_dir())
        if start is None or end is None or not live:
            return [],_quality0(key,pair,start,end,"no_data" if live else "unavailable")
        # Preserve causal preceding trades and permit verified L2 from a recent captured snapshot.
        warm_start=start-600_000
        selected=[c for c in entries if c.t<end and c.t+SLOT_MS>warm_start and not c.partial]
        visible=[c for c in entries if c.t<end and c.t+SLOT_MS>start]
        signature=(key,pair,start,end,tuple((x.path,x.n,x.mtime_ns,x.partial) for x in [*selected,*visible]))
        with self._lock:
            if self._cache is not None and self._cache[0]==signature:
                return self._cache[1]
            self._cache=(signature,_scan(key,pair,start,end,selected,visible,self.flow_window_seconds))
            return self._cache[1]


def _quality0(key,pair,start,end,status):
    return {"source":key,"pair":pair,"start":_iso(start),"end":_iso(end),"status":status,
            "events_native":0,"counts":{},"gaps":[],"checksum":{"status":"not_available","verified":0,"failed":0},
            "native_start":None,"native_end":None,"notes":[]}


def _missing_slots(start,end,chunks):
    found={x.t for x in chunks if not x.partial}
    active={x.t for x in chunks if x.partial}
    periods=[]
    for t in range((start//SLOT_MS)*SLOT_MS,end,SLOT_MS):
        if t in found: continue
        reason="unsealed_chunk" if t in active else "no_sealed_chunk"
        lo,hi=max(start,t),min(end,t+SLOT_MS)
        if periods and periods[-1][1]==lo and periods[-1][2]==reason:
            periods[-1]=(periods[-1][0],hi,reason)
        else:
            periods.append((lo,hi,reason))
    return [_gap(a,b,c) for a,b,c in periods]


def _gap(a,b,reason):
    return {"start":_iso(a),"end":_iso(b),"start_ms":a,"end_ms":b,"reason":reason}


def _scan(key,pair,start,end,chunks,visible,flow_window_seconds):
    flow_ns=flow_window_seconds*1_000_000_000
    out=[]
    quality=_quality0(key,pair,start,end,"no_data")
    quality["gaps"]=_missing_slots(start,end,visible)
    quality["sealed_chunks"]=sum(not x.partial for x in visible)
    quality["partial_chunks"]=sum(x.partial for x in visible)
    if not chunks:
        return out,quality
    counts=Counter()
    w5=deque()
    w30=deque()
    buy_sum=sell_sum=sq_sum=volume_cvd=0.
    segment=0
    segment_start=None
    boot=session=None
    prev_seq=prev_row_ns=prev_market_ns=None
    prev_mid=quote_state=last_trade_id=prev_trade_ns=None
    last_quote_ns=None
    fresh_book=Book()
    last_depth=None
    trusted_wire=None
    pending_quote=None
    compressed=0
    truncated=False
    last_chunk=None
    first_capture_ns=last_capture_ns=None
    failed_wire=None
    verified_trade_rows={}
    trade_wire=None
    trade_wire_ns=None

    def reset(t,reason,from_ns=None, preserve_session=False):
        nonlocal segment,segment_start,prev_mid,prev_market_ns,quote_state,last_quote_ns
        nonlocal fresh_book,last_depth,trusted_wire,pending_quote,buy_sum,sell_sum,sq_sum,volume_cvd,last_trade_id,session,prev_trade_ns
        segment+=1
        segment_start=t
        if not preserve_session:
            session=None
        prev_mid=prev_market_ns=quote_state=last_quote_ns=None
        fresh_book=Book()
        last_depth=trusted_wire=pending_quote=last_trade_id=prev_trade_ns=None
        w5.clear(); w30.clear()
        buy_sum=sell_sum=sq_sum=volume_cvd=0.
        if start<=t//1_000_000<end:
            counts["segment_breaks"]+=1
            prev=(from_ns if from_ns is not None else t)//1_000_000
            quality["gaps"].append(_gap(max(start,min(prev,t//1_000_000)),t//1_000_000,reason))

    for chunk in chunks:
        if compressed+chunk.n>MAX_COMPRESSED_BYTES:
            truncated=True
            break
        compressed+=chunk.n
        counts["chunks_scanned"]+=1
        if last_chunk is not None and (chunk.boot!=last_chunk.boot or chunk.ordinal!=last_chunk.ordinal+1 or chunk.t>last_chunk.t+SLOT_MS):
            reset(chunk.t*1_000_000,"chunk_or_boot_discontinuity",prev_row_ns)
            prev_seq=None
        last_chunk=chunk
        rows_before_chunk=len(out)
        counts_before_chunk=counts.copy()
        bounds_before_chunk=(first_capture_ns,last_capture_ns)
        gaps_before_chunk=len(quality["gaps"])
        try:
            with gzip.open(chunk.path, mode="rt",encoding="utf-8") as file:
                for line in file:
                    counts["raw_rows_scanned"]+=1
                    if counts["raw_rows_scanned"]>MAX_RAW_ROWS or len(out)>=MAX_NATIVE_POINTS:
                        truncated=True
                        break
                    d=json.loads(line)
                    ns=d.get("recv_ns")
                    if type(ns) is not int or ns<=0 or d.get("schema")!=1 or d.get("boot")!=chunk.boot:
                        raise ValueError("invalid raw archive envelope")
                    t=ns//1_000_000
                    displayed=start<=t<end
                    if t>=end:
                        # Continue reading this sealed member to validate its gzip CRC without analyzing later events.
                        continue
                    s=d.get("seq")
                    if type(s) is not int or s<1:
                        raise ValueError("invalid collector sequence")
                    if boot!=chunk.boot or (prev_seq is not None and s!=prev_seq+1):
                        reset(ns,"boot_change" if boot!=chunk.boot else "missing_collector_record",prev_row_ns)
                    if prev_row_ns is not None and ns<prev_row_ns:
                        reset(ns,"wall_clock_regression",prev_row_ns)
                        counts["wall_clock_regressions"]+=1
                    if prev_row_ns is not None and ns-prev_row_ns>10_000_000_000:
                        reset(ns,"recording_silence_over_10s",prev_row_ns)
                        counts["recording_silences"]+=1
                    prev_row_ns=ns; prev_seq=s; boot=chunk.boot
                    if displayed:
                        first_capture_ns=ns if first_capture_ns is None else min(ns,first_capture_ns)
                        last_capture_ns=ns if last_capture_ns is None else max(ns,last_capture_ns)
                    kind=d.get("kind")
                    if kind=="connected":
                        reset(ns,"connection_start")
                        session=d.get("session")
                        continue
                    if kind in {"disconnected","shutdown"}:
                        reset(ns,kind)
                        if displayed and kind=="disconnected" and d.get("reason")!="stopped":
                            counts["connection_interruptions"]+=1
                        continue
                    if kind=="synchronized":
                        if displayed:
                            counts["sync_markers"]+=1
                        continue
                    if kind=="trade_sequence_anomaly" and d.get("symbol")==pair:
                        reset(ns,"trade_sequence_anomaly",preserve_session=True)
                        if displayed:
                            counts["trade_sequence_anomalies"]+=1
                        continue
                    if kind not in {"wire","quote","trade"}:
                        continue
                    if session is None:
                        # A bounded scan may start in a previously synchronized boot.
                        session=d.get("session")
                    elif d.get("session")!=session:
                        reset(ns,"session_changed_without_marker",prev_market_ns)
                        session=d.get("session")
                    if kind=="wire":
                        trusted_wire=None
                        pending_quote=None
                        failed_wire=None
                        verified_trade_rows={}
                        trade_wire=trade_wire_ns=None
                        try:
                            obj=parse(d["message"])
                            if obj.get("channel")=="trade" and obj.get("type")=="update":
                                trade_wire=s;trade_wire_ns=ns
                                verified_trade_rows={row["trade_id"]:row for row in obj["data"] if row.get("symbol")==pair}
                            if obj.get("channel")=="book":
                                for item in obj.get("data",[]):
                                    if item.get("symbol")!=pair:
                                        continue
                                    typ=obj.get("type")
                                    if typ=="snapshot" or fresh_book.ready:
                                        state=fresh_book.commit(typ,item)
                                        pending_quote=state
                                        trusted_wire=s
                                        last_depth=float(sum(fresh_book.asks.values(),Decimal(0))+sum(fresh_book.bids.values(),Decimal(0)))
                                        if displayed: counts["raw_book_checksums_verified"]+=1
                                    elif displayed:
                                        counts["unverified_raw_updates_without_snapshot"]+=1
                        except (ValueError, ArithmeticError, KeyError, TypeError, AttributeError):
                            reset(ns,"invalid_wire_or_book_checksum",preserve_session=True)
                            failed_wire=s
                            if displayed: counts["raw_book_checksums_failed"]+=1
                        continue
                    if d.get("symbol")!=pair:
                        continue
                    if failed_wire is not None and d.get("wire_seq")==failed_wire:
                        if displayed: counts["records_quarantined_after_wire_anomaly"]+=1
                        continue
                    if prev_market_ns is not None and ns<prev_market_ns:
                        reset(ns,"market_receive_clock_regression",preserve_session=True)
                    if segment_start is None:
                        segment_start=ns
                    duration=None
                    trade_price=ret=raw_depth=None
                    signed=qbuy=qsell=0.
                    if kind=="quote":
                        values=tuple(_n(d.get(a)) for a in ("bid","ask","bid_qty","ask_qty"))
                        if any(v is None or v<=0 for v in values) or values[0]>=values[1]:
                            if displayed: counts["invalid_quotes"]+=1
                            reset(ns,"invalid_quote",preserve_session=True)
                            continue
                        if pending_quote is not None and d.get("wire_seq")==trusted_wire:
                            if not all(d.get(k)==v for k,v in pending_quote.items()):
                                if displayed: counts["normalized_quote_mismatches"]+=1
                                reset(ns,"normalized_quote_differs_from_wire",preserve_session=True)
                                continue
                            raw_depth=last_depth
                            if displayed: counts["raw_verified_quotes"]+=1
                        elif displayed:
                            counts["normalized_quote_recorder_validated_only"]+=1
                        quote_state=(values,raw_depth)
                        last_quote_ns=ns
                        mid=(values[0]+values[1])/2
                        ret=math.log(mid/prev_mid) if prev_mid is not None else None
                        if ret is not None:
                            val=ret*ret
                            w30.append((ns,val));sq_sum+=val
                        prev_mid=mid
                        if displayed: counts["quotes"]+=1
                    else:
                        trade_price=_n(d.get("price")); signed=_n(d.get("qty"))
                        side=d.get("taker_side"); trade_id=d.get("trade_id")
                        if trade_price is None or trade_price<=0 or signed is None or signed<=0 or side not in ("buy","sell") or type(trade_id) is not int:
                            if displayed: counts["invalid_trades"]+=1
                            reset(ns,"invalid_signed_trade",preserve_session=True)
                            continue
                        if trade_wire==d.get("wire_seq") and trade_wire is not None:
                            raw=verified_trade_rows.get(trade_id)
                            if (raw is None or ns!=trade_wire_ns or raw.get("side")!=side or
                                    raw.get("timestamp")!=d.get("exchange_ts") or
                                    raw.get("ord_type")!=d.get("ord_type") or
                                    Decimal(raw.get("price"))!=Decimal(str(d["price"])) or
                                    Decimal(raw.get("qty"))!=Decimal(str(d["qty"]))):
                                if displayed: counts["normalized_trade_mismatches"]+=1
                                reset(ns,"normalized_trade_differs_from_wire",preserve_session=True)
                                continue
                            if displayed: counts["raw_verified_trades"]+=1
                        elif displayed:
                            counts["normalized_trade_recorder_only"]+=1
                        if last_trade_id is not None and trade_id!=last_trade_id+1:
                            if displayed: counts["observed_trade_id_discontinuities"]+=1
                            reset(ns,"observed_trade_id_discontinuity",preserve_session=True)
                            segment_start=ns
                            duration=None
                        qbuy=signed if side=="buy" else 0.
                        qsell=signed if side=="sell" else 0.
                        last_trade_id=trade_id
                        duration=(ns-prev_trade_ns)/1e9 if prev_trade_ns is not None else None
                        prev_trade_ns=ns
                        buy_notional,sell_notional=qbuy*trade_price,qsell*trade_price
                        w5.append((ns,buy_notional,sell_notional));buy_sum+=buy_notional;sell_sum+=sell_notional
                        volume_cvd+=qbuy-qsell
                        if displayed: counts["trades"]+=1
                    while w5 and w5[0][0]<ns-flow_ns:
                        _,b,v=w5.popleft();buy_sum-=b;sell_sum-=v
                    while w30 and w30[0][0]<ns-30_000_000_000:
                        _,q=w30.popleft();sq_sum-=q
                    prev_market_ns=ns
                    if not displayed:
                        continue
                    row={"t":t,"i":len(out)+1,"native_seq":s,"segment":segment,
                         "kind":kind,"trade_price":trade_price,"volume":signed,
                         "buy_volume":qbuy,"sell_volume":qsell,"cvd":volume_cvd,
                         "log_return":ret,"volatility":math.sqrt(max(0.,sq_sum)) if ns-segment_start>=30_000_000_000 and w30 else None,
                         "tfi":max(-1.,min(1.,(buy_sum-sell_sum)/(buy_sum+sell_sum))) if ns-segment_start>=flow_ns and buy_sum+sell_sum>1e-12 else None,
                         "intensity":len(w5)/flow_window_seconds if ns-segment_start>=flow_ns else None,
                         "duration":duration,"exchange_ts":d.get("exchange_ts")}
                    # Never carry a book across gaps or a quote older than the 10s analysis limit.
                    if quote_state is not None and last_quote_ns is not None and ns-last_quote_ns<=10_000_000_000:
                        (bid,ask,bsize,asize),depth=quote_state
                        mid=(bid+ask)/2
                        row.update(bid=bid,ask=ask,mid=mid,spread=(ask-bid)/mid*10000,
                                   obi=(bsize-asize)/(bsize+asize),depth=depth,
                                   microprice=(ask*bsize+bid*asize)/(bsize+asize),
                                   bid_qty=bsize,ask_qty=asize)
                    out.append(row)
        except (OSError, EOFError, ValueError, UnicodeError, TypeError, KeyError, RecursionError):
            # A corrupt sealed gzip must not contribute even prefix samples from that file.
            raw_scanned=counts["raw_rows_scanned"]
            counts=counts_before_chunk
            counts["raw_rows_scanned"]=raw_scanned
            counts["corrupted_chunks"]+=1
            del quality["gaps"][gaps_before_chunk:]
            a,b=max(start,chunk.t),min(end,chunk.t+SLOT_MS)
            if a<b:
                quality["gaps"].append(_gap(a,b,"corrupted_sealed_chunk"))
            del out[rows_before_chunk:]
            first_capture_ns,last_capture_ns=bounds_before_chunk
            reset(max(start,chunk.t)*1_000_000,"corrupted_sealed_chunk")
            prev_row_ns=prev_seq=None
        if truncated:
            break

    if truncated:
        boundary=max(start,out[-1]["t"]+1 if out else start)
        if boundary<end:
            quality["gaps"].append(_gap(boundary,end,"analysis_limit_reached"))
    if first_capture_ns is not None:
        first,last=first_capture_ns//1_000_000,last_capture_ns//1_000_000
        # A first/last tick does not certify the full edge of a nominal archive chunk.
        if first-start>10_000:
            quality["gaps"].append(_gap(start,first,"no_recorded_events_at_start"))
        if end-last>10_000 and not truncated:
            quality["gaps"].append(_gap(last,end,"no_recorded_events_at_end"))
    quality["gaps"].sort(key=lambda g:(g["start_ms"],g["end_ms"],g["reason"]))
    # Sort duplicate boots by timestamp for display but never merge their segment or rolling state.
    if any(b["t"]<a["t"] for a,b in zip(out,out[1:])):
        counts["display_reordered_cross_boot_or_clock"]+=1
        out.sort(key=lambda i:(i["t"],i["segment"],i["native_seq"]))
    for i,p in enumerate(out,1):
        p["i"]=i
    def describe(metric,kind=None):
        data=[v[metric] for v in out if v.get(metric) is not None and (kind is None or v["kind"]==kind)]
        return {"observations":len(data),"mean":math.fsum(data)/len(data),"min":min(data),"max":max(data),"median":median(data)} if data else {"observations":0}
    bad=counts["raw_book_checksums_failed"]+counts["normalized_quote_mismatches"]+counts["normalized_trade_mismatches"]
    check="anomaly" if bad else "verified_in_window" if counts["raw_verified_quotes"] and not counts["normalized_quote_recorder_validated_only"] else "partially_verified" if counts["raw_verified_quotes"] else "recorder_only" if counts["normalized_quote_recorder_validated_only"] else "not_available"
    status="partial" if out and (truncated or quality["gaps"] or bad) else "available" if out else "no_data"
    quality.update(status=status,
        checksum={"status":check,"verified":counts["raw_book_checksums_verified"],"failed":bad,
                  "normalized_quotes_reconciled":counts["raw_verified_quotes"]},
        events_native=len(out),counts=dict(counts),truncated=truncated,bytes_scanned_compressed=compressed,
        native_start=_iso(out[0]["t"]) if out else None,native_end=_iso(out[-1]["t"]) if out else None,
        statistics={m:describe(m,kind) for m,kind in [("spread","quote"),("log_return","quote"),("depth","quote"),
                                                     ("duration","trade"),("trade_price","trade"),("tfi","trade")]},
        notes=["Only sealed gzip chunks are read. File slots do not certify continuous venue coverage.",
               "Clock: collector receipt. Points are native signed trades and checked recorded BBO rows. Trades never synthesize quotes.",
               "Depth means summed base across 10 recorded levels per side; present only after an independently checked raw Kraken snapshot.",
               f"OBI and microprice use best-level quantities; TFI uses signed quote notional. TFI/intensity use trailing {flow_window_seconds} seconds. Duration is seconds between signed trades in one segment.",
               "No signals, fills, P&L or connection to a trading client are simulated here."],
    )
    return out,quality
