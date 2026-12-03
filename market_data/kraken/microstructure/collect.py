#!/usr/bin/env python3
"""Kraken Spot v2 public market-data source recorder. No order endpoints."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import gzip
import json
import os
from pathlib import Path
import shutil
import signal
import sys
import time
import uuid
import zlib

PAIRS = ("BTC/EUR", "ETH/EUR", "SOL/EUR")
ENDPOINT = "wss://ws.kraken.com/v2"
SCHEMA = 1
DEPTH = 10
CHUNK_S = 300
GIB = 1024**3


class ValidationError(ValueError):
    pass


class StorageLimit(RuntimeError):
    pass


def finite_decimal(value):
    out = Decimal(value)
    if not out.is_finite():
        raise ValidationError("nonfinite book or trade decimal")
    return out


class Book:
    def __init__(self):
        self.bids = {}
        self.asks = {}
        self.ready = False

    @staticmethod
    def digit_string(value):
        return format(value, "f").replace(".", "").lstrip("0")

    def checksum(self):
        def row(levels, reverse):
            return "".join(
                self.digit_string(price) + self.digit_string(levels[price])
                for price in sorted(levels, reverse=reverse)[:10]
            )
        return zlib.crc32((row(self.asks, False) + row(self.bids, True)).encode("ascii"))

    def commit(self, msg_type, item):
        if msg_type == "snapshot":
            self.bids, self.asks, self.ready = {}, {}, False
        elif msg_type != "update" or not self.ready:
            raise ValidationError("update before initial snapshot")
        for side, reverse in (("bids", True), ("asks", False)):
            target = getattr(self, side)
            for x in item.get(side, []):
                price = finite_decimal(x["price"])
                qty = finite_decimal(x["qty"])
                if price <= 0 or qty < 0:
                    raise ValidationError("non-positive price or negative book quantity")
                if qty:
                    # Equal Decimal keys can have different encodings; preserve the latest wire form.
                    target.pop(price, None)
                    target[price] = qty
                else:
                    target.pop(price, None)
            setattr(self, side, {p: target[p] for p in sorted(target, reverse=reverse)[:DEPTH]})
        expected = item.get("checksum")
        actual = self.checksum()
        if type(expected) is not int or expected != actual:
            raise ValidationError(f"book CRC32 mismatch: expected={expected!r}, local={actual}")
        if not self.asks or not self.bids or max(self.bids) >= min(self.asks):
            raise ValidationError("empty or crossed book")
        self.ready = True
        bid, ask = max(self.bids), min(self.asks)
        return {"bid": str(bid), "ask": str(ask), "bid_qty": str(self.bids[bid]),
                "ask_qty": str(self.asks[ask]), "checksum": actual}


def parse(raw):
    return json.loads(raw, parse_float=Decimal)


class Sink:
    def __init__(self, path, min_free, max_bytes):
        self.path = Path(path)
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.min_free, self.max_bytes = min_free, max_bytes
        self.last_flush = time.monotonic()
        self.boot = uuid.uuid4().hex
        self.no = -1
        self.seq = 0
        self.base = None
        self.fp = None
        self.gz = None
        self.bucket = None
        self.sealed_bytes = sum(p.stat().st_size for p in self.path.glob("*/*.jsonl.gz*") if p.is_file())
        self.check_storage()

    def check_storage(self):
        free = shutil.disk_usage(self.path).free
        total = self.sealed_bytes + (0 if self.fp is None else self.fp.tell())
        if free < self.min_free or total >= self.max_bytes:
            raise StorageLimit(f"free_bytes={free}, collection_bytes={total}; refusing to discard data")

    def append(self, kind, received_ns=None, monotonic_ns=None, **data):
        wall = time.time_ns() if received_ns is None else received_ns
        mono = time.monotonic_ns() if monotonic_ns is None else monotonic_ns
        bucket = wall // (CHUNK_S * 1_000_000_000)
        if bucket != self.bucket:
            self.close()
            self.check_storage()
            self.no += 1
            date = datetime.fromtimestamp(bucket * CHUNK_S, timezone.utc)
            folder = self.path / date.strftime("%Y-%m-%d")
            folder.mkdir(mode=0o700, exist_ok=True)
            self.base = folder / f"{date:%H%M}-{self.boot}-{self.no:06d}.jsonl.gz"
            self.fp = self.base.with_suffix(".gz.partial").open("xb")
            self.gz = gzip.GzipFile(filename="", mode="wb", fileobj=self.fp, mtime=0, compresslevel=3)
            self.bucket = bucket
        self.seq += 1
        record = {"schema": SCHEMA, "boot": self.boot, "seq": self.seq, "kind": kind,
                  "recv_ns": wall, "mono_ns": mono, **data}
        self.gz.write((json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n").encode())
        now = time.monotonic()
        if now - self.last_flush >= 5:
            self.last_flush = now
            self.gz.flush()
            self.fp.flush()
            os.fsync(self.fp.fileno())
            self.check_storage()

    def close(self):
        if self.gz is None:
            return
        self.gz.close()
        self.fp.flush()
        os.fsync(self.fp.fileno())
        self.sealed_bytes += self.fp.tell()
        self.fp.close()
        self.base.with_suffix(".gz.partial").rename(self.base)
        directory = os.open(self.base.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        self.fp = self.gz = None
        self.bucket = None


def read_id(item):
    value = item.get("trade_id")
    if type(value) is not int or value < 0:
        raise ValidationError("missing/invalid Kraken trade sequence")
    return value


async def collector(sink, seconds, mode, snapshot_seconds):
    from websockets.asyncio.client import connect

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    if seconds:
        loop.call_later(seconds, stop.set)
    last_trade = {}
    counts = Counter()
    failures = 0
    sink.append("startup", pairs=list(PAIRS), endpoint=ENDPOINT, depth=DEPTH, archive_format="gzip/jsonl", mode=mode, l2_snapshot_seconds=snapshot_seconds)
    try:
        while not stop.is_set():
            session = uuid.uuid4().hex
            book = {s: Book() for s in PAIRS}
            ready = set()
            accepted = set()
            last_bbo = {}
            last_quote_mono = {}
            last_l2_mono = {}
            frame = 0
            t0 = time.monotonic()
            deadline = t0 + 25
            sink.append("connecting", session=session, mode=mode)
            try:
                async with connect(ENDPOINT, open_timeout=10, close_timeout=2, ping_interval=15,
                                   ping_timeout=10, max_queue=64, max_size=2**20) as ws:
                    sink.append("connected", session=session, mode=mode)
                    for i, channel in enumerate(("book", "trade"), start=1):
                        params = {"channel": channel, "symbol": list(PAIRS), "snapshot": channel == "book"}
                        if channel == "book":
                            params["depth"] = DEPTH
                        await ws.send(json.dumps({"method": "subscribe", "params": params, "req_id": i}))
                    while not stop.is_set():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=2)
                        except TimeoutError:
                            if time.monotonic() - t0 >= 10:
                                raise ValidationError("socket idle >10s (no heartbeat or market frame)")
                            continue
                        stamp, mono = time.time_ns(), time.monotonic_ns()
                        t0 = time.monotonic()
                        raw = raw if isinstance(raw, str) else raw.decode("utf-8")
                        frame += 1
                        wire_seq = None
                        if mode == "full":
                            sink.append("wire", stamp, mono, session=session, frame=frame, message=raw)
                            wire_seq = sink.seq
                        obj = parse(raw)
                        if obj.get("method") == "subscribe":
                            if obj.get("success") is not True:
                                raise ValidationError(f"subscription rejected: {obj.get('error')}")
                            val = obj["result"]
                            channel, symbol = val["channel"], val["symbol"]
                            accepted.add((channel, symbol))
                            sink.append("subscription_ack", stamp, mono, session=session, channel=channel,
                                        symbol=symbol, frame=frame)
                            counts[f"ack:{channel}:{symbol}"] += 1
                        typ, channel = obj.get("type"), obj.get("channel")
                        if channel == "book":
                            for item in obj.get("data", []):
                                s = item["symbol"]
                                state = book[s].commit(typ, item)
                                ready.add(s)
                                counts[f"book_verified:{s}"] += 1
                                bbo = tuple(state[k] for k in ("bid", "ask", "bid_qty", "ask_qty"))
                                changed = s not in last_bbo or bbo != last_bbo[s]
                                fresh_sample = mono - last_quote_mono.get(s, 0) >= 1_000_000_000
                                if mode == "full" or changed or fresh_sample:
                                    sink.append("quote", stamp, mono, session=session, symbol=s, frame=frame,
                                                source_type=typ, exchange_ts=item.get("timestamp"), wire_seq=wire_seq,
                                                bbo_changed=changed, **state)
                                    last_quote_mono[s] = mono
                                    counts[f"quote:{s}"] += 1
                                last_bbo[s] = bbo
                                if snapshot_seconds and (s not in last_l2_mono or mono-last_l2_mono[s] >= snapshot_seconds*1_000_000_000):
                                    sink.append("l2_sample", stamp, mono, session=session, symbol=s, frame=frame,
                                                exchange_ts=item.get("timestamp"), checksum=state["checksum"],
                                                bids=[[str(p), str(q)] for p,q in book[s].bids.items()],
                                                asks=[[str(p), str(q)] for p,q in book[s].asks.items()])
                                    last_l2_mono[s] = mono
                                    counts[f"l2_sample:{s}"] += 1
                        elif channel == "trade" and typ == "update":
                            for item in obj.get("data", []):
                                s = item["symbol"]
                                seq = read_id(item)
                                price, qty = finite_decimal(item["price"]), finite_decimal(item["qty"])
                                if s not in book or item["side"] not in ("buy", "sell") or not item.get("timestamp") or min(price,qty) <= 0:
                                    raise ValidationError("malformed trade fields")
                                prior = last_trade.get(s)
                                if prior is not None and prior + 1 != seq:
                                    sink.append("trade_sequence_anomaly", stamp, mono, session=session,
                                                symbol=s, prior=prior, current=seq, wire_seq=wire_seq, frame=frame)
                                    counts[f"trade_sequence_anomaly:{s}"] += 1
                                    if seq <= prior:
                                        continue
                                last_trade[s] = seq
                                sink.append("trade", stamp, mono, session=session, symbol=s,
                                            exchange_ts=item["timestamp"], taker_side=item["side"],
                                            qty=str(qty), price=str(price), trade_id=seq, wire_seq=wire_seq, frame=frame,
                                            ord_type=item.get("ord_type"))
                                counts[f"trade:{s}"] += 1
                        elif channel == "heartbeat" and mode == "compact":
                            sink.append("heartbeat", stamp, mono, session=session, frame=frame)
                        elif channel == "status":
                            for item in obj.get("data", []):
                                sink.append("exchange_status", stamp, mono, session=session, frame=frame,
                                            system=item.get("system"))
                                if item.get("system") not in (None, "online"):
                                    raise ValidationError(f"Kraken market status {item.get('system')!r}")
                        if len(accepted) == 2 * len(PAIRS) and ready == set(PAIRS):
                            if deadline < float("inf"):
                                sink.append("synchronized", stamp, mono, session=session, pairs=list(PAIRS))
                                print("SYNCHRONIZED " + " ".join(PAIRS), flush=True)
                                deadline = float("inf")
                                failures = 0
                        elif time.monotonic() > deadline:
                            raise ValidationError("subscription acknowledgements or snapshots incomplete")
                    sink.append("disconnected", session=session, reason="stopped")
            except StorageLimit:
                raise
            except (OSError, ValueError, KeyError, TypeError, ArithmeticError, asyncio.TimeoutError) as e:
                sink.append("disconnected", session=session, reason=f"{type(e).__name__}: {e}")
                counts["disconnect_errors"] += 1
                print(f"{session} disconnected: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
                failures += 1
            except Exception as e:
                from websockets.exceptions import WebSocketException
                if not isinstance(e, WebSocketException):
                    raise
                sink.append("disconnected", session=session, reason=f"{type(e).__name__}: {e}")
                counts["disconnect_errors"] += 1
                print(f"{session} disconnected: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
                failures += 1
            if not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), timeout=min(60, 5 * max(failures, 1)))
                except TimeoutError:
                    pass
    finally:
        try:
            sink.append("shutdown", counts=dict(counts))
        finally:
            sink.close()
        print(json.dumps(dict(counts), sort_keys=True), flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--duration", default=0, type=int, help="seconds, zero means continuous")
    ap.add_argument("--min-free-gib", default=3, type=float)
    ap.add_argument("--max-gib", default=24, type=float)
    ap.add_argument("--mode", choices=("compact", "full"), default="compact")
    ap.add_argument("--l2-snapshot-seconds", default=0, type=int, help="sample real verified book states; zero disables")
    args = ap.parse_args()
    if args.duration < 0 or args.max_gib <= 0 or args.min_free_gib < 0 or args.l2_snapshot_seconds<0:
        ap.error("invalid duration/storage settings")
    os.umask(0o077)
    try:
        sink = Sink(args.out, args.min_free_gib * GIB, args.max_gib * GIB)
        asyncio.run(collector(sink, args.duration, args.mode, args.l2_snapshot_seconds))
    except StorageLimit as e:
        print(f"STORAGE_LIMIT: {e}", file=sys.stderr)
        return 72
    return 0


if __name__ == "__main__":
    sys.exit(main())
