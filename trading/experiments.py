"""Research artifacts and data checks; execution remains entirely native."""

import hashlib
import io
import json
from pathlib import Path
import zipfile

import pandas as pd
from nautilus_trader.model.data import BarType
from .data import catalog
from .storage import atomic_json, clean, ConfigurationError


def data_quality(config, allow_gaps=False):
    datasets = []
    event_datasets = []
    for spec in config.data:
        ids = (
            [spec.instrument_id] if spec.instrument_id else (spec.instrument_ids or [])
        )
        kinds = spec.bar_types or (
            [f"{key}-{spec.bar_spec}-EXTERNAL" for key in ids] if spec.bar_spec else []
        )
        if not kinds:
            query = spec.query
            starts = [
                pd.Timestamp(t)
                for t in (query.get("start"), config.start)
                if t is not None
            ]
            ends = [
                pd.Timestamp(t) for t in (query.get("end"), config.end) if t is not None
            ]
            query["start"] = max(starts).isoformat() if starts else None
            query["end"] = min(ends).isoformat() if ends else None
            events = catalog(spec.catalog_path).query(**query)
            digest = hashlib.sha256()
            for event in events:
                digest.update(
                    json.dumps(type(event).to_dict(event), sort_keys=True).encode()
                    + b"\n"
                )
            stamps = [event.ts_event for event in events]
            event_datasets.append(
                {
                    "data_type": str(spec.data_cls),
                    "catalog_path": str(Path(spec.catalog_path).resolve()),
                    "available": len(events),
                    "sha256": digest.hexdigest(),
                    "first_event_ns": min(stamps) if stamps else None,
                    "last_event_ns": max(stamps) if stamps else None,
                    "coverage": None,
                    "status": "native_event_validation",
                    "chronological": stamps == sorted(stamps),
                }
            )
        for kind in kinds:
            step = int(BarType.from_str(kind).spec.timedelta.value)
            starts = [
                pd.Timestamp(t).value
                for t in (spec.start_time, config.start)
                if t is not None
            ]
            ends = [
                pd.Timestamp(t).value
                for t in (spec.end_time, config.end)
                if t is not None
            ]
            start = max(starts) if starts else None
            end = min(ends) if ends else None
            bars = catalog(spec.catalog_path).bars(
                bar_types=[kind], filter_expr=spec.query.get("filter_expr")
            )
            selected = [
                b
                for b in bars
                if (start is None or b.ts_event >= start)
                and (end is None or b.ts_event <= end)
            ]
            stamps = [b.ts_event for b in selected]
            lo = (
                ((start + step - 1) // step) * step
                if start is not None
                else (min(stamps) if stamps else None)
            )
            hi = (
                (end // step) * step
                if end is not None
                else (max(stamps) if stamps else None)
            )
            expected = (
                max(0, (hi - lo) // step + 1)
                if lo is not None and hi is not None
                else 0
            )
            unique = sorted(set(stamps))
            gaps = []
            cursor = lo
            for stamp in unique:
                if cursor is not None and stamp > cursor:
                    gaps.append(
                        {
                            "start_ns": cursor,
                            "end_ns": stamp - step,
                            "count": (stamp - cursor) // step,
                        }
                    )
                cursor = stamp + step
            if cursor is not None and hi is not None and cursor <= hi:
                gaps.append(
                    {
                        "start_ns": cursor,
                        "end_ns": hi,
                        "count": (hi - cursor) // step + 1,
                    }
                )
            missing = sum(g["count"] for g in gaps)
            invalid = 0
            for b in selected:
                o, h, l, c, v = [
                    x.as_double() for x in (b.open, b.high, b.low, b.close, b.volume)
                ]
                import math

                invalid += not (
                    all(math.isfinite(x) for x in (o, h, l, c, v))
                    and min(o, h, l, c) > 0
                    and v >= 0
                    and h >= max(o, l, c)
                    and l <= min(o, h, c)
                )
            digest = hashlib.sha256()
            normalized_digest = hashlib.sha256()
            for b in selected:
                digest.update(
                    json.dumps(type(b).to_dict(b), sort_keys=True).encode() + b"\n"
                )
                normalized = type(b).to_dict(b)
                normalized["ts_init"] = b.ts_event
                normalized_digest.update(
                    json.dumps(normalized, sort_keys=True).encode() + b"\n"
                )
            delayed = sum(b.ts_init != b.ts_event for b in selected)
            incomplete = sum(t > pd.Timestamp.now(tz="UTC").value for t in stamps)
            corrupt = (
                invalid
                or len(stamps) != len(unique)
                or stamps != sorted(stamps)
                or any(t % step for t in stamps)
                or incomplete
            )
            datasets.append(
                {
                    "bar_type": kind,
                    "interval_ns": step,
                    "catalog_path": str(Path(spec.catalog_path).resolve()),
                    "expected": expected,
                    "available": len(selected),
                    "coverage": len(unique) / expected if expected else 0,
                    "missing_count": missing,
                    "missing_ranges": [
                        {
                            **g,
                            "start": pd.Timestamp(g["start_ns"], tz="UTC").isoformat(),
                            "end": pd.Timestamp(g["end_ns"], tz="UTC").isoformat(),
                        }
                        for g in gaps
                    ],
                    "duplicates": len(stamps) - len(unique),
                    "chronological": stamps == sorted(stamps),
                    "invalid_ohlcv": invalid,
                    "incomplete": incomplete,
                    "aligned": all(t % step == 0 for t in stamps),
                    "first_close_ns": min(stamps) if stamps else None,
                    "last_close_ns": max(stamps) if stamps else None,
                    "sha256": digest.hexdigest(),
                    "normalized_sha256": normalized_digest.hexdigest(),
                    "availability_lag_records": delayed,
                    "clock_policy": "Historical native Bar ts_init is normalized to ts_event at native catalog read; source preserved. Tick/book clocks unchanged. Streaming with delayed bars is blocked; use an eager run.",
                    "invalid": bool(
                        corrupt
                        or not stamps
                        or (delayed and config.chunk_size is not None)
                    ),
                }
            )
    blocked = any(
        not d["available"] or not d["chronological"] for d in event_datasets
    ) or any(d["invalid"] or (d["missing_count"] and not allow_gaps) for d in datasets)
    return {
        "status": "blocked"
        if blocked
        else "warning"
        if any(d["missing_count"] for d in datasets)
        else "passed"
        if datasets or event_datasets
        else "not_applicable",
        "allow_gaps": allow_gaps,
        "policy": "Any missing bar blocks by default. Override permits gaps only, never corrupt OHLCV. Closed timestamps, inclusive native bounds; no interpolation. Tick/book validation remains native.",
        "datasets": datasets,
        "event_datasets": event_datasets,
    }


def save_artifacts(result, output):
    output = Path(output)
    (output / "report.html").write_text(
        research_html(
            {
                k: v
                for k, v in result.items()
                if k not in ("bars", "signals", "reports", "equity_curve")
            }
        ),
        encoding="utf-8",
    )
    atomic_json(output / "metrics.json", result.get("metrics", {}))
    sources = {}
    for spec in result.get("strategies", []):
        name = spec.get("name", "")
        path = Path(__file__).resolve().parents[1] / "strategies" / (name + ".py")
        if (
            path.parent.resolve()
            == (Path(__file__).resolve().parents[1] / "strategies").resolve()
            and path.is_file()
        ):
            sources[name] = {
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "matches_loaded_source": hashlib.sha256(path.read_bytes()).hexdigest()
                == spec.get("source_hash"),
                "source": path.read_text(),
            }
    atomic_json(output / "strategy_sources.json", sources)
    pd.DataFrame(result.get("equity_curve", [])).to_csv(
        output / "equity.csv", index=False
    )
    # Native position lifecycles are trades; snapshots remain native, not rebuilt.
    pd.DataFrame(result.get("reports", {}).get("positions", [])).to_csv(
        output / "trades.csv", index=False
    )
    atomic_json(
        output / "manifest.json",
        {
            k: result.get(k)
            for k in (
                "id",
                "created_at",
                "status",
                "strategies",
                "period",
                "nautilus_version",
                "integration_sha256",
                "owner_pid",
                "data_quality",
                "instruments",
                "native_bar_sha256",
            )
        },
    )


def export_zip(directory, include_market_data=False):
    directory = Path(directory)
    result_path = directory / "result.json"
    if not result_path.exists():
        result_path = directory / "error.json"
    result = json.loads(result_path.read_text())
    # Explicit artifact allowlist; never export arbitrary files or .env.
    names = [
        "config.json",
        "metrics.json",
        "manifest.json",
        "strategy_sources.json",
        "data_quality.json",
        "result.json",
        "error.json",
        "orders.csv",
        "fills.csv",
        "order_fills.csv",
        "positions.csv",
        "trades.csv",
        "equity.csv",
        "tearsheet.html",
        "report.html",
    ]
    secrets = set()
    sensitive = (
        "secret",
        "password",
        "token",
        "credential",
        "api_key",
        "apikey",
        "authorization",
    )

    def collect(value):
        if isinstance(value, dict):
            for k, v in value.items():
                if (
                    any(term in k.lower() for term in sensitive)
                    and isinstance(v, str)
                    and v
                ):
                    secrets.add(v)
                collect(v)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    collect(result)
    for name in ("config.json", "manifest.json", "metrics.json"):
        if (directory / name).is_file():
            collect(json.loads((directory / name).read_text()))

    def redact(data):
        text = data.decode("utf-8")
        import html

        variants = {
            v
            for secret in secrets
            for v in (secret, json.dumps(secret)[1:-1], html.escape(secret))
        }
        for secret in sorted(variants, key=len, reverse=True):
            text = text.replace(secret, "[REDACTED]")
        return text.encode("utf-8")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in names:
            path = directory / name
            if path.is_file():
                content = path.read_bytes()
                if name == "result.json":
                    # Market bars are opt-in, not smuggled through the full result JSON.
                    value = json.loads(content)
                    value.pop("bars", None)
                    content = json.dumps(value, ensure_ascii=False).encode()
                archive.writestr(name, redact(content))
        if include_market_data:
            # Stored run bars, never today's mutable catalog; verify provenance.
            if not result.get("bars"):
                raise ConfigurationError(
                    "Market data unavailable for this run; no current-catalog substitution."
                )
            archive.writestr(
                "market_data.csv",
                redact(pd.DataFrame(result["bars"]).to_csv(index=False).encode()),
            )
        archive.writestr(
            "README.txt",
            "Independent native Nautilus experiment. fees/P&L currencies and metric conventions are recorded in result.json. Market data is optional; missing data is never interpolated.\n",
        )
    return buffer.getvalue()


def performance(result):
    """Account equity performance, separate from native per-position statistics."""
    from decimal import Decimal

    curve = result.get("equity_curve", [])
    venue = (result.get("config", {}).get("venues") or [{}])[0]
    balance = venue.get("starting_balances", [])

    def money(value):
        amount, currency = str(value).replace(",", "").rsplit(" ", 1)
        return float(Decimal(amount)), currency

    currency = balance[0].split()[-1] if balance else None
    # Only a single funding currency can be valued without historical FX.
    initial = sum(money(v)[0] for v in balance if money(v)[1] == currency)
    supported = bool(curve) and all(
        money(v)[1] == currency or money(v)[0] == 0 for v in balance
    )
    final = curve[-1]["equity"] if supported else None
    net = final - initial if final is not None else None
    fees = {}
    for row in result.get("reports", {}).get("fills", []):
        amount, code = money(row["commission"])
        fees[code] = fees.get(code, 0) + amount
    fees_quote = sum(fees.values()) if all(code == currency for code in fees) else None
    positions = result.get("reports", {}).get("positions", [])
    closed = [
        p
        for p in positions
        if p.get("ts_closed") and str(p["ts_closed"]) not in ("NaT", "<NA>")
    ]
    realized = []
    for p in positions:
        value = p.get("realized_pnl")
        if value:
            amount, code = money(value)
            if code != currency:
                break
            realized.append(amount)
    # Native realized P&L includes commissions in settlement currency.
    realized_total = (
        sum(realized)
        if len(realized) == len([p for p in positions if p.get("realized_pnl")])
        else None
    )
    closed_values = [money(p["realized_pnl"]) for p in closed if p.get("realized_pnl")]
    closed_net = [amount for amount, code in closed_values if code == currency]
    closed_complete = bool(closed) and len(closed_values) == len(closed)
    monthly = []
    if supported and initial > 0:
        observed = [p for p in curve if not p.get("initial_capital_anchor")]
        series = pd.Series(
            [p["equity"] for p in observed],
            index=pd.to_datetime(
                [p["timestamp"] for p in observed], format="ISO8601", utc=True
            ),
        ).sort_index()
        previous = initial
        for stamp, value in series.resample("ME").last().dropna().items():
            monthly.append(
                {
                    "month": stamp.strftime("%Y-%m"),
                    "return": float(value / previous - 1) if previous > 0 else None,
                    "equity": float(value),
                }
            )
            previous = value
    return clean(
        {
            "currency": currency,
            "cash_total": curve[-1].get("cash_total") if curve else None,
            "cash_available": curve[-1].get("cash_available") if curve else None,
            "open_position_value": curve[-1].get("position_value") if curve else None,
            "sharpe_ratio": result.get("chart_statistics", {}).get("sharpe_ratio"),
            "max_drawdown": result.get("chart_statistics", {}).get("max_drawdown"),
            "slippage_cost": None,
            "slippage_model": venue.get("fill_model"),
            "initial_equity": initial if supported else None,
            "final_equity": final,
            "net_pnl": net,
            "gross_pnl_before_commissions": net + fees_quote
            if net is not None and fees_quote is not None
            else None,
            "commissions": fees,
            "return": net / initial if net is not None and initial > 0 else None,
            "realized_net_pnl": realized_total,
            "unrealized_pnl": net - realized_total
            if net is not None and realized_total is not None
            else None,
            "win_rate": sum(amount > 0 for amount, code in closed_values)
            / len(closed_values)
            if closed_complete
            else None,
            "closed_trades": len(closed),
            "fills": len(result.get("reports", {}).get("fills", [])),
            "expectancy_net": sum(closed_net) / len(closed_net)
            if closed_complete and len(closed_net) == len(closed)
            else None,
            "monthly_returns": monthly,
            "conventions": "Total return and monthly returns use marked account equity and recorded initial capital, not cash changes. Native realized P&L includes settlement-currency commissions; unrealized is its equity reconciliation residual. Closed trades are native position lifecycles/snapshots; no forced liquidation. No FX fee conversion. Slippage is embedded in native fill prices, not an additional fee.",
        }
    )


def research_html(result):
    import html

    # Standalone readable fallback for failed runs and native metric conventions.
    return (
        '<!doctype html><meta charset="utf-8"><title>Neo research report</title><h1>Experiment '
        + html.escape(result["id"])
        + "</h1><p>"
        + html.escape(result["status"])
        + '</p><p><a href="tearsheet.html">Native Nautilus Tearsheet (completed runs)</a></p><pre>'
        + html.escape(json.dumps(clean(result), ensure_ascii=False, indent=2))
        + "</pre>"
    )
