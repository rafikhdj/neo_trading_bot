#!/usr/bin/env python3
"""Replay sealed Kraken v2 full wire data without a network or trading client."""
from __future__ import annotations

import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import re
import sys

if __package__:
    from .collect import Book, PAIRS, SCHEMA, ValidationError, finite_decimal, parse, read_id
else:
    from collect import Book, PAIRS, SCHEMA, ValidationError, finite_decimal, parse, read_id

NAME = re.compile(r"^\d{4}-([0-9a-f]{32})-(\d{6,})\.jsonl\.gz$")


class ReplayError(ValueError):
    pass


def require(cond, msg):
    if not cond:
        raise ReplayError(msg)


def chunk_index(folder):
    boots = {}
    for path in folder.glob("*/*.jsonl.gz"):
        m = NAME.fullmatch(path.name)
        require(m is not None, f"invalid sealed filename: {path.name}")
        boot, ordinal = m[1], int(m[2])
        rows = boots.setdefault(boot, {})
        require(ordinal not in rows, f"{boot}: duplicate chunk ordinal {ordinal}")
        rows[ordinal] = path
    require(boots, "no sealed chunks")
    return boots


def rows_for_boot(chunks, boot, counts):
    require(0 in chunks, f"{boot}: missing initial chunk; no trusted snapshot")
    require(sorted(chunks) == list(range(len(chunks))), f"{boot}: missing chunk ordinal(s)")
    prev_seq = 0
    prev_mono = -1
    prev_wall = -1
    for ordinal in sorted(chunks):
        path = chunks[ordinal]
        try:
            with gzip.open(path, 'rt', encoding='utf-8') as fp:
                for lineno, line in enumerate(fp, 1):
                    x = json.loads(line)
                    tag = f"{path.name}:{lineno}"
                    require(x.get('schema') == SCHEMA and x.get('boot') == boot, f"{tag}: wrong schema or boot")
                    require(x.get('seq') == prev_seq+1, f"{tag}: missing/repeated row seq; after {prev_seq}")
                    mono, wall = x.get('mono_ns'), x.get('recv_ns')
                    require(type(mono) is int and mono >= prev_mono, f"{tag}: monotonic clock regressed")
                    require(type(wall) is int and wall > 0, f"{tag}: invalid wall clock")
                    if wall < prev_wall:
                        counts['wall_clock_regressions'] += 1
                    prev_seq, prev_mono, prev_wall = x['seq'], mono, wall
                    yield x
        except (OSError, EOFError, json.JSONDecodeError) as e:
            raise ReplayError(f"{path.name}: incomplete/corrupt sealed gzip/JSONL: {e}") from e
    require(prev_seq>0, f"{boot}: no rows")


def canonical(record):
    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()+b"\n"


def audit(folder: Path, emit=None, finalized=False):
    """Check all sealed chunks. Unsealed/open sessions cannot qualify a complete data day."""
    indexes = chunk_index(folder)
    partial = len(list(folder.glob("*/*.jsonl.gz.partial")))
    counts = Counter()
    spans = {}
    max_gap = Counter()
    led = hashlib.sha256()
    for boot,chunks in sorted(indexes.items()):
        cur = None
        last_trade = {}
        last_quote = {}
        prev_row = {}
        connecting = None
        # Order within a boot from its durable chunk and record sequence, never exchange_ts.
        for x in rows_for_boot(chunks, boot, counts):
            kind=x['kind']
            counts[kind]+=1
            prev_row=x
            wall=x['recv_ns']; mono=x['mono_ns']
            if boot not in spans:
                spans[boot]=[wall,wall]
                require(kind=='startup', f"{boot}: missing startup marker")
            else:
                spans[boot][0]=min(spans[boot][0],wall)
                spans[boot][1]=max(spans[boot][1],wall)
            if kind=='startup':
                require(x['seq']==1, f"{boot}: repeated startup")
                require(x.get('mode','legacy_full')!='compact', f"{boot}: compact BBO cannot be replayed as full L2")
                continue
            if kind=='connecting':
                require(cur is None and connecting is None, f"{boot}: overlapping connection attempt")
                connecting=x['session']
                continue
            if kind=='connected':
                require(cur is None and connecting in (None,x['session']), f"{boot}: connected without gap marker for last session")
                connecting=None
                cur={'id':x['session'],'books':{s:Book() for s in PAIRS},'frame':0,'pending':[],
                     'poisoned':False,'ready':False,'seen':set(),'wire':None,'failure':None}
                last_quote.clear()
                continue
            if kind=='shutdown':
                require(cur is None and connecting is None, f"{boot}: shutdown without disconnect")
                continue
            if kind=='disconnected' and cur is None:
                require(x.get('reason')!='stopped' and connecting in (None, x['session']),
                        f"{boot}: disconnect without a matching connection")
                counts['connection_attempt_failures']+=1
                connecting=None
                continue
            require(cur is not None and x.get('session')==cur['id'], f"{boot}: wrong/missing session for {kind}")
            cs=cur
            if kind=='wire':
                require(not cs['pending'], f"{boot}: normalized row absent for previous wire frame")
                require(not cs['poisoned'], f"{boot}: wire after invalid state; missing reconnect")
                cs['frame']+=1
                require(x.get('frame',cs['frame'])==cs['frame'], f"{boot}: missing/repeated wire frame")
                cs['wire']=x
                p=cs['pending']
                try:
                    m=parse(x['message'])
                    typ,ch=m.get('type'),m.get('channel')
                    if m.get('method')=='subscribe':
                        if m.get('success') is not True:
                            raise ValidationError("subscription rejected")
                        y=m['result']
                        cs['seen'].add((y['channel'],y['symbol']))
                    if ch=='book':
                        for item in m['data']:
                            s=item['symbol']
                            b=cs['books'][s]
                            post=b.commit(typ,item)
                            p.append(dict(kind='quote',symbol=s,source_type=typ,exchange_ts=item.get('timestamp'),**post))
                            counts[f'crc32:{s}']+=1
                            # Independent canonical depth reconstructed from raw, not from recorded BBO.
                            record=dict(boot=boot,session=cs['id'],frame=cs['frame'],kind='book',
                                        source_type=typ,symbol=s,recv_ns=wall,mono_ns=mono,
                                        exchange_ts=item.get('timestamp'),checksum=post['checksum'],
                                        bids=[[str(k),str(v)] for k,v in b.bids.items()],
                                        asks=[[str(k),str(v)] for k,v in b.asks.items()])
                            blob=canonical(record);led.update(blob)
                            if emit: emit.write(blob)
                            if s in last_quote:
                                dur=mono-last_quote[s]
                                max_gap[s]=max(max_gap[s],dur)
                            last_quote[s]=mono
                    elif ch=='trade' and typ=='update':
                        for item in m['data']:
                            s=item['symbol']; i=read_id(item)
                            require(s in PAIRS, f"{boot}: unscheduled symbol {s}")
                            qty,px=finite_decimal(item['qty']),finite_decimal(item['price'])
                            if item.get('side') not in ('buy','sell') or not item.get('timestamp') or min(qty,px)<=0:
                                raise ValidationError("unusable trade fields")
                            prior=last_trade.get(s)
                            if prior is not None and prior+1!=i:
                                p.append(dict(kind='trade_sequence_anomaly',symbol=s,prior=prior,current=i))
                                counts['venue_trade_id_discontinuities']+=1
                                if i<=prior:
                                    continue
                            last_trade[s]=i
                            ev=dict(kind='trade',symbol=s,exchange_ts=item['timestamp'],taker_side=item['side'],
                                    qty=str(qty),price=str(px),trade_id=i,ord_type=item.get('ord_type'))
                            p.append(ev)
                            blob=canonical(dict(boot=boot,session=cs['id'],frame=cs['frame'],
                                                recv_ns=wall,mono_ns=mono,**ev))
                            led.update(blob)
                            if emit: emit.write(blob)
                    elif ch=='status' and any(v.get('system') not in (None,'online') for v in m.get('data',[])):
                        raise ValidationError("exchange system status is not online")
                except (KeyError,ValueError,TypeError,ArithmeticError) as e:
                    # Any validated records emitted before this failing item still precede the gap.
                    cs['poisoned']=True
                    cs['failure']=str(e)
                    counts['invalid_wire_frames']+=1
            elif kind in ('quote','trade','trade_sequence_anomaly'):
                require(cs['pending'], f"{boot}: normalized {kind} has no corresponding raw item")
                pre=cs['pending'].pop(0); w=cs['wire']
                require(x.get('wire_seq')==w['seq'] and (wall,mono)==(w['recv_ns'],w['mono_ns']),
                        f"{boot}: normalized {kind} not tied to same received frame")
                require(x.get('frame',cs['frame'])==cs['frame'], f"{boot}: normalized {kind} wrong frame")
                require(all(x.get(k)==v for k,v in pre.items()), f"{boot}: normalized {kind} differs from raw replay")
                counts[f'checked:{kind}:{x["symbol"]}']+=1
            elif kind=='synchronized':
                require(not cs['pending'] and not cs['poisoned'] and
                        all(b.ready for b in cs['books'].values()) and
                        cs['seen']=={(channel,s) for channel in ('book','trade') for s in PAIRS},
                        f"{boot}: synchronization marker before all snapshots/ACKs")
                require(not cs['ready'],f"{boot}: repeated synchronization")
                cs['ready']=True
            elif kind=='disconnected':
                require(not cs['pending'],f"{boot}: normalized row missing at disconnect")
                if x.get('reason')!='stopped':
                    counts['connection_interruptions']+=1
                elif cs['poisoned']:
                    raise ReplayError(f"{boot}: normal disconnect incorrectly hides invalid frame")
                cur=None
            elif kind in ('subscription_ack','exchange_status','l2_sample','heartbeat'):
                pass  # ancillary; market state comes from wire.
            else:
                raise ReplayError(f"{boot}: unsupported record kind {kind!r}")
        if connecting is not None:
            counts['unsealed_connection_attempts']+=1
        if cur is not None:
            require(not cur['pending'], f"{boot}: final wire frame not fully materialized in sealed data")
            counts['unsealed_active_sessions']+=1
        if prev_row.get('kind')!='shutdown':
            counts['boots_without_shutdown']+=1
    ordered=sorted((a,b,k) for k,(a,b) in spans.items())
    overlaps=sum(b1>a2 for (_,b1,_),(a2,_,_) in zip(ordered,ordered[1:]))
    if finalized:
        require(not partial and not overlaps and len(ordered)==1 and
                counts['shutdown']==1 and counts['synchronized']>=1 and
                all(counts[f'checked:trade:{s}'] and counts[f'checked:quote:{s}'] for s in PAIRS) and
                not any(counts[k] for k in ('unsealed_active_sessions','invalid_wire_frames','connection_interruptions',
                                             'venue_trade_id_discontinuities','wall_clock_regressions',
                                             'unsealed_connection_attempts','connection_attempt_failures')),
                'sealed full-capture acceptance refused: partial, cross-boot, missing paired streams or a quality anomaly')
    return {'replay_completed': True,'finalized_strict': finalized,'boots':spans,'overlapping_boot_wall_intervals':overlaps,
            'partial_chunks_excluded':partial,'counts':dict(sorted(counts.items())),
            'longest_verified_book_gap_ns_by_symbol':dict(max_gap),'canonical_depth_and_trade_sha256':led.hexdigest(),
            'note':'Non-overlap across receive-clock boots cannot prove no external market-data gaps; strict result does not qualify whole UTC days.'}


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder",type=Path)
    ap.add_argument("--events",type=Path,help="new local replay JSONL data file")
    ap.add_argument("--finalized",action="store_true",help="strict acceptance for one sealed sample with no reported anomalies")
    a=ap.parse_args()
    try:
        if a.events:
            with a.events.open('xb') as fp:
                try:
                    r=audit(a.folder,fp,a.finalized)
                except BaseException:
                    a.events.unlink(missing_ok=True)
                    raise
        else:
            r=audit(a.folder,finalized=a.finalized)
        print(json.dumps(r,sort_keys=True,indent=2))
    except ReplayError as e:
        print(f"REPLAY_INVALID: {e}",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    sys.exit(main())
