"""Independent native experiments, quality gates and research artifacts."""

import io
import json
import zipfile

import pandas as pd
import pytest
from nautilus_trader.model.instruments import CurrencyPair
from trading.backtesting import execute, research_config
from trading.experiments import data_quality, export_zip
from trading.data import catalog
from dashboard.__main__ import BacktestApp
from test.test_native_trading import (
    native_catalog as native_catalog,
    offline as offline,
)
from test.native_fixtures import native_data, history


def run(path, instrument, output, **kwargs):
    return execute(
        research_config("moving_average", str(instrument.id), path=path, **kwargs),
        output,
        tearsheet=False,
    )


def financial(result):
    return [
        {
            k: r[k]
            for k in (
                "instrument_id",
                "order_side",
                "last_qty",
                "last_px",
                "commission",
                "ts_event",
            )
        }
        for r in result["reports"]["fills"]
    ]


def test_independent_reproducible_runs_and_accounting(native_catalog, tmp_path):
    path, i = native_catalog
    one = run(path, i, tmp_path / "one")
    two = run(path, i, tmp_path / "two")
    assert one["id"] != two["id"]
    assert one["metrics"] == two["metrics"]
    assert one["chart_statistics"] == two["chart_statistics"]
    assert financial(one) == financial(two)
    assert (
        one["data_quality"]["datasets"][0]["sha256"]
        == two["data_quality"]["datasets"][0]["sha256"]
    )
    changed = run(
        path,
        i,
        tmp_path / "changed",
        parameters={"short_window": 3, "long_window": 8},
        capital=100,
    )
    assert changed["metrics"]["initial_equity"] == 100
    assert one["metrics"]["initial_equity"] == 50
    assert financial(changed) != financial(one)
    again = run(path, i, tmp_path / "again")
    assert again["metrics"] == one["metrics"]
    assert financial(again) == financial(one)
    metrics = one["metrics"]
    final = one["equity_curve"][-1]
    assert final["cash_total"] + final["position_value"] == pytest.approx(
        final["equity"]
    )
    assert metrics["initial_equity"] + metrics["net_pnl"] == pytest.approx(
        metrics["final_equity"]
    )
    assert metrics["realized_net_pnl"] + metrics["unrealized_pnl"] == pytest.approx(
        metrics["net_pnl"]
    )
    assert metrics["gross_pnl_before_commissions"] - sum(
        metrics["commissions"].values()
    ) == pytest.approx(metrics["net_pnl"])
    compounded = 1
    for month in metrics["monthly_returns"]:
        compounded *= 1 + month["return"]
    assert compounded - 1 == pytest.approx(metrics["return"])
    with pytest.raises(FileExistsError):
        run(path, i, tmp_path / "one")


def test_two_instruments_do_not_share_positions(native_catalog, tmp_path):
    path, btc = native_catalog
    raw = CurrencyPair.to_dict(btc)
    raw.update(id="ETH/EUR.KRAKEN", raw_symbol="ETHEUR", base_currency="ETH")
    eth = CurrencyPair.from_dict(raw)
    catalog(path).write_data([eth])
    _, bars, _ = native_data(history(), eth)
    catalog(path).write_data(bars)
    a = run(path, btc, tmp_path / "btc")
    b = run(path, eth, tmp_path / "eth")
    assert {r["instrument_id"] for r in a["reports"]["fills"]} == {str(btc.id)}
    assert {r["instrument_id"] for r in b["reports"]["fills"]} == {str(eth.id)}
    assert len(a["reports"]["fills"]) == len(b["reports"]["fills"])
    assert a["metrics"]["net_pnl"] == pytest.approx(b["metrics"]["net_pnl"])


def test_missing_bars_blocked_override_persisted(native_catalog, tmp_path):
    path, i = native_catalog
    # Requested boundaries include three missing closes before the stored history.
    cfg = research_config(
        "moving_average", str(i.id), path=path, start="2025-12-31T23:50Z"
    )
    q = data_quality(cfg)
    assert q["status"] == "blocked"
    assert q["datasets"][0]["missing_count"] == 3
    assert q["datasets"][0]["coverage"] < 1
    failed = tmp_path / "failed"
    with pytest.raises(ValueError, match="incomplete"):
        execute(cfg, failed, tearsheet=False)
    error = json.loads((failed / "error.json").read_text())
    assert error["status"] == "failed"
    assert error["data_quality"]["status"] == "blocked"
    assert not (failed / "fills.csv").exists()
    r = execute(cfg, tmp_path / "override", tearsheet=False, allow_gaps=True)
    assert r["data_quality"]["allow_gaps"] is True
    assert r["data_quality"]["status"] == "warning"
    assert len(r["bars"]) == 100


def test_research_export_complete_and_secrets_redacted(native_catalog, tmp_path):
    path, i = native_catalog
    directory = tmp_path / "research"
    r = run(path, i, directory)
    # The export must not include arbitrary files and must redact credential fields.
    config = json.loads((directory / "config.json").read_text())
    config["api_secret"] = "do-not-export-this"
    (directory / "config.json").write_text(json.dumps(config))
    (directory / ".env").write_text("OTHER_SECRET=should-never-be-read")
    (directory / "orders.csv").write_text("example\ndo-not-export-this\n")
    with zipfile.ZipFile(io.BytesIO(export_zip(directory))) as archive:
        names = set(archive.namelist())
        assert {
            "config.json",
            "metrics.json",
            "manifest.json",
            "data_quality.json",
            "orders.csv",
            "positions.csv",
            "fills.csv",
            "trades.csv",
            "equity.csv",
            "report.html",
        } <= names
        assert ".env" not in names and "market_data.csv" not in names
        assert all(b"do-not-export-this" not in archive.read(n) for n in names)
    with zipfile.ZipFile(io.BytesIO(export_zip(directory, True))) as archive:
        assert len(pd.read_csv(archive.open("market_data.csv"))) == len(r["bars"])


def test_history_load_does_not_execute_and_preserves_old_runs(
    native_catalog, tmp_path, monkeypatch
):
    path, i = native_catalog
    app = BacktestApp(tmp_path / "runtime", path)
    directory = app.path / "experiments" / ("c" * 32)
    r = run(path, i, directory)

    def forbidden(*args, **kwargs):
        raise AssertionError("Loading cannot execute")

    monkeypatch.setattr("dashboard.__main__.execute", forbidden)
    restored = BacktestApp(app.path, path)
    state = restored.snapshot()
    assert state["experiments"][0]["metrics"] == r["metrics"]
    assert state["experiments"][0]["id"] == r["id"]
    assert (directory / "result.json").is_file()


@pytest.mark.parametrize("defect", ["duplicates", "unordered", "unaligned"])
def test_catalog_quality_detects_corruption(native_catalog, monkeypatch, defect):
    from types import SimpleNamespace

    path, i = native_catalog
    bars = catalog(path).bars(bar_types=[f"{i.id}-5-MINUTE-LAST-EXTERNAL"])
    if defect == "duplicates":
        bars.insert(1, bars[0])
    elif defect == "unordered":
        bars[0], bars[1] = bars[1], bars[0]
    else:
        raw = type(bars[0]).to_dict(bars[0])
        raw["ts_event"] += 1
        bars[0] = type(bars[0]).from_dict(raw)
    monkeypatch.setattr(
        "trading.experiments.catalog",
        lambda path: SimpleNamespace(bars=lambda **kwargs: bars),
    )
    quality = data_quality(
        research_config("moving_average", str(i.id), path=path), allow_gaps=True
    )
    assert quality["status"] == "blocked"
    assert quality["datasets"][0]["invalid"]


def test_failed_experiment_survives_reload_and_exports(native_catalog, tmp_path):
    path, i = native_catalog
    app = BacktestApp(tmp_path / "runtime", path)
    directory = app.path / "experiments" / ("d" * 32)
    with pytest.raises(ValueError):
        execute(
            research_config("moving_average", str(i.id), path=path, start="2026-03-01"),
            directory,
            tearsheet=False,
        )
    restored = BacktestApp(app.path, path).snapshot()
    assert restored["experiments"][0]["status"] == "failed"
    with zipfile.ZipFile(io.BytesIO(export_zip(directory))) as archive:
        assert json.loads(archive.read("error.json"))["status"] == "failed"
        assert "report.html" in archive.namelist()


def test_monthly_returns_compound_and_cash_is_not_pnl():
    from trading.experiments import performance

    r = {
        "config": {"venues": [{"starting_balances": ["100 EUR", "0 BTC"]}]},
        "reports": {"positions": [], "fills": []},
        "equity_curve": [
            {"timestamp": "2026-01-31T12:00Z", "equity": 110, "cash_total": 0},
            {"timestamp": "2026-02-28T12:00Z", "equity": 99, "cash_total": 0},
        ],
    }
    m = performance(r)
    assert m["net_pnl"] == -1
    assert m["return"] == pytest.approx(-0.01)
    assert m["monthly_returns"][0]["return"] == pytest.approx(0.1)
    assert m["monthly_returns"][1]["return"] == pytest.approx(-0.1)


def test_first_bar_fee_is_included_in_drawdown_anchor(monkeypatch):
    from types import SimpleNamespace
    from trading import reporting

    monkeypatch.setattr(reporting, "native_reports", lambda engine: {})
    observer = SimpleNamespace(
        bars=[],
        equity=[
            {"timestamp": "2026-01-01T10:00Z", "equity": 99},
            {"timestamp": "2026-01-01T10:05Z", "equity": 99},
            {"timestamp": "2026-01-01T10:10Z", "equity": 99},
        ],
    )
    engine = SimpleNamespace(cache=SimpleNamespace(accounts=lambda: []))
    result = reporting.report_payload(engine, observer, None, False, 100)
    assert result["equity_curve"][0]["equity"] == 100
    assert result["chart_statistics"]["max_drawdown"] == pytest.approx(0.01)


def test_rest_reception_clock_normalized_without_mutating_source(
    native_catalog, tmp_path
):
    from nautilus_trader.model.data import Bar

    path, instrument = native_catalog
    baseline = run(path, instrument, tmp_path / "baseline")
    source = catalog(path).bars(bar_types=[f"{instrument.id}-5-MINUTE-LAST-EXTERNAL"])
    reception = source[-1].ts_event + 123456789
    delayed_path = tmp_path / "delayed-catalog"
    store = catalog(delayed_path)
    store.write_data([instrument])
    delayed = [
        Bar(b.bar_type, b.open, b.high, b.low, b.close, b.volume, b.ts_event, reception)
        for b in source
    ]
    store.write_data(delayed)
    normalized = run(delayed_path, instrument, tmp_path / "normalized")
    assert financial(baseline) == financial(normalized)
    assert baseline["metrics"] == normalized["metrics"]
    quality = normalized["data_quality"]["datasets"][0]
    assert quality["availability_lag_records"] == 100
    assert quality["sha256"] != quality["normalized_sha256"]
    assert (
        quality["normalized_sha256"]
        == baseline["data_quality"]["datasets"][0]["sha256"]
    )
    assert all(
        b.ts_init == reception
        for b in store.bars(bar_types=[f"{instrument.id}-5-MINUTE-LAST-EXTERNAL"])
    )


def test_delayed_bar_clock_respects_requested_event_bounds(native_catalog, tmp_path):
    from nautilus_trader.model.data import Bar

    path, instrument = native_catalog
    source = catalog(path).bars(bar_types=[f"{instrument.id}-5-MINUTE-LAST-EXTERNAL"])
    delayed_path = tmp_path / "delayed-bounded"
    store = catalog(delayed_path)
    store.write_data([instrument])
    store.write_data(
        [
            Bar(
                b.bar_type,
                b.open,
                b.high,
                b.low,
                b.close,
                b.volume,
                b.ts_event,
                source[-1].ts_event + 123456789,
            )
            for b in source
        ]
    )
    start = pd.Timestamp(source[10].ts_event, tz="UTC").isoformat()
    end = pd.Timestamp(source[20].ts_event, tz="UTC").isoformat()
    result = run(delayed_path, instrument, tmp_path / "bounded", start=start, end=end)
    assert len(result["bars"]) == 11
    assert result["period"]["first_event_ns"] == source[10].ts_event
    assert result["period"]["last_event_ns"] == source[20].ts_event


def test_interrupted_running_marker_becomes_failed_without_replay(
    native_catalog, tmp_path, monkeypatch
):
    from trading.storage import atomic_json

    path, i = native_catalog
    app = BacktestApp(tmp_path / "runtime", path)
    directory = app.path / "experiments" / ("f" * 32)
    config = json.loads(research_config("moving_average", str(i.id), path=path).json())
    entry = {
        "id": "f" * 32,
        "status": "running",
        "owner_pid": 2147483647,
        "config": config,
        "duration_seconds": 0,
    }
    atomic_json(directory / "config.json", config)
    atomic_json(directory / "overview.json", entry)

    def dead(*args):
        raise ProcessLookupError()

    monkeypatch.setattr("os.kill", dead)
    restored = BacktestApp(app.path, path).snapshot()
    assert restored["experiments"][0]["status"] == "failed"
    assert (
        json.loads((directory / "error.json").read_text())["error"]["type"]
        == "InterruptedRun"
    )
