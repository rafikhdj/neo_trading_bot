import json
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.request import urlopen, Request
from urllib.error import HTTPError
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest
from dashboard.__main__ import BacktestApp, handler_for
from dashboard.strategy_notes import strategy_definition
from strategies import get_strategies
from trading.storage import atomic_json
from trading.backtesting import research_config, execute
from test.test_native_trading import native_catalog, offline


@pytest.fixture
def server(native_catalog, tmp_path):
    path, instrument = native_catalog
    app = BacktestApp(tmp_path / "runtime", path)
    http = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(app))
    thread = Thread(target=http.serve_forever, daemon=True)
    thread.start()
    try:
        yield app, "http://127.0.0.1:" + str(http.server_port)
    finally:
        http.shutdown()
        http.server_close()
        thread.join()


def get(url):
    with urlopen(url) as response:
        return json.load(response)


@pytest.mark.parametrize("path", ["/", "/backtests", "/paper", "/live", "/strategy"])
def test_native_pages(server, path):
    app, url = server
    with urlopen(url + path) as response:
        page = response.read().decode()
        assert "Backtesting" in page
        assert "Nautilus" in page or "native.js" in page


def test_independent_real_session_states_no_sqlite_inference(server):
    app, url = server
    for mode in ["paper", "live"]:
        key = app.sessions.create(
            "moving_average", "BTC/EUR.KRAKEN", mode=mode, catalog=app.catalog_path
        )
        atomic_json(
            app.sessions.directory(key) / "status.json",
            {"status": "running", "updated_at": "2000-01-01T00:00:00Z"},
        )
    paper = get(url + "/api/paper")
    live = get(url + "/api/live")
    assert len(paper) == len(live) == 1
    assert set(paper).isdisjoint(live)
    assert next(iter(paper.values()))["status"] == "unavailable"
    assert next(iter(live.values()))["status"] == "unavailable"


def test_no_http_live_activation_or_path_traversal(server):
    app, url = server
    for endpoint in ["/api/live/activate", "/api/live/start", "/api/live/order"]:
        with pytest.raises(HTTPError) as failure:
            urlopen(
                Request(
                    url + endpoint,
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                )
            )
        assert failure.value.code == 404
    for path in ["/../.env", "/reports/../../.env"]:
        with pytest.raises(HTTPError) as failure:
            urlopen(url + path)
        assert failure.value.code == 404


def test_bad_origin_and_exchange_rejected(server):
    app, url = server
    with pytest.raises(HTTPError) as failure:
        urlopen(
            Request(
                url + "/api/run",
                data=b"{}",
                headers={"Origin": "https://elsewhere.invalid"},
            )
        )
    assert failure.value.code == 403
    with pytest.raises(ValueError):
        app.start(
            {
                "instrument_id": "BTC/EUR.KRAKEN",
                "exchange": "IBKR",
                "strategy": "moving_average",
            }
        )


def test_native_history_survives_dashboard_restart(server, tmp_path):
    app, url = server
    key = "a" * 32
    result = execute(
        research_config("moving_average", "BTC/EUR.KRAKEN", path=app.catalog_path),
        app.path / "experiments" / key,
        tearsheet=False,
    )
    state = get(url + "/api/results")
    assert state["strategies"]["moving_average"]["result"]["id"] == key
    assert len(state["experiments"]) == 1
    with urlopen(url + "/reports/" + key + "/fills.csv") as response:
        assert b"client_order_id" in response.read()
    resumed = BacktestApp(app.path, app.catalog_path)
    assert (
        resumed.snapshot()["strategies"]["moving_average"]["result"]["id"]
        == result["id"]
    )
    assert get(url + "/api/experiment?id=" + key) == result


def test_twelve_mathematical_notes_still_match_unchanged_sources():
    for key, spec in get_strategies().items():
        definition = strategy_definition(key, spec)
        assert definition["verified"] and definition["notes"]["entry"]
        assert definition["notes"]["formulas"]


def test_native_javascript_syntax_and_escape():
    binary = shutil.which("node")
    if not binary:
        pytest.fail("Node is required for dashboard JavaScript verification.")
    for name in [
        "common",
        "workspace",
        "native",
        "index",
        "backtests",
        "paper",
        "strategy",
    ]:
        subprocess.run(
            [binary, "--check", str(Path("dashboard") / (name + ".js"))],
            check=True,
            capture_output=True,
        )
    script = "const fs=require('fs'),vm=require('vm');vm.runInThisContext(fs.readFileSync('dashboard/common.js','utf8'));vm.runInThisContext(fs.readFileSync('dashboard/native.js','utf8'));if(reportTable([{value:'<script>bad</script>'}]).includes('<script>'))process.exit(1);if(experimentMetrics(null).pnl!==null)process.exit(2);"
    subprocess.run([binary, "-e", script], check=True, capture_output=True)


def test_backtest_history_displays_compact_readable_rows():
    # Use a minimal DOM in a VM: inspect actual generated HTML without a browser dependency.
    script = r"""
const fs=require('fs'),vm=require('vm');
const nodes={'#search':{value:''},'#content':{},'#message':{}};
const context=vm.createContext({console,Intl,Date,Number,JSON,encodeURIComponent,document:{querySelector:s=>nodes[s]},wireMenus:()=>{}});
vm.runInContext(fs.readFileSync('dashboard/common.js','utf8'),context);
vm.runInContext(fs.readFileSync('dashboard/native.js','utf8'),context);
vm.runInContext('getJSON=()=>new Promise(()=>{})',context);
vm.runInContext(fs.readFileSync('dashboard/backtests.js','utf8'),context);
const result=vm.runInContext(`experimentRow({id:'1234567890',status:'error',config:{engine:{strategies:[{config:{strategy_name:'momentum',bar_type:'BTC/EUR.KRAKEN-5-MINUTE-LAST-EXTERNAL',parameters:{lookback:10}}}]}},error:{message:'<unsafe>'}})`,context);
for(const text of ['momentum','BTC/EUR.KRAKEN','5 MINUTE','lookback = 10','Erreur','Détails','&lt;unsafe&gt;'])if(!result.includes(text))throw Error(text);
if(result.includes('strategy_name')||result.includes('tearsheet.html')||result.includes('<unsafe>'))throw Error('Raw config, nonexistent report or unsafe HTML');
context.URLSearchParams=URLSearchParams;context.location={search:'?name=moving_average'};
const strategyScript=fs.readFileSync('dashboard/strategy.js','utf8');
vm.runInContext(strategyScript.slice(0,strategyScript.lastIndexOf('(async()=>')),context);
vm.runInContext("getJSON=async()=>({config:{engine:{strategies:[{config:{strategy_name:'rsi'}}]}}})",context);
vm.runInContext("loadRun('another-strategy-run')",context).then(()=>{throw Error('Mismatched strategy accepted')},e=>{if(!e.message.includes('ne correspond pas'))throw e});

"""
    subprocess.run(
        [shutil.which("node"), "-e", script], check=True, capture_output=True
    )


@pytest.mark.parametrize("error_type", [ConnectionResetError, BrokenPipeError])
def test_browser_disconnect_does_not_escape_handler(monkeypatch, error_type):
    from http.server import BaseHTTPRequestHandler

    handler_type = handler_for(None)
    handler = object.__new__(handler_type)
    handler.close_connection = False

    def disconnected(self):
        raise error_type("Browser disconnected")

    monkeypatch.setattr(BaseHTTPRequestHandler, "handle", disconnected)
    handler.handle()
    assert handler.close_connection


def test_handler_keeps_unexpected_errors_visible(monkeypatch):
    from http.server import BaseHTTPRequestHandler

    handler_type = handler_for(None)
    handler = object.__new__(handler_type)

    def unexpected(self):
        raise RuntimeError("Unexpected application error")

    monkeypatch.setattr(BaseHTTPRequestHandler, "handle", unexpected)
    with pytest.raises(RuntimeError, match="Unexpected application error"):
        handler.handle()


def test_http_research_export_and_failed_history(server):
    import io
    import zipfile

    app, url = server
    key = "e" * 32
    directory = app.path / "experiments" / key
    execute(
        research_config("moving_average", "BTC/EUR.KRAKEN", path=app.catalog_path),
        directory,
        tearsheet=False,
    )
    with urlopen(url + "/api/export?id=" + key) as response:
        assert response.headers["Content-Type"] == "application/zip"
        archive = zipfile.ZipFile(io.BytesIO(response.read()))
        assert {
            "config.json",
            "metrics.json",
            "data_quality.json",
            "equity.csv",
            "report.html",
        } <= set(archive.namelist())
    with pytest.raises(HTTPError):
        urlopen(url + "/api/export?id=../../.env")
    # The detail page exposes history selection/comparison and separate sections.
    with urlopen(url + "/strategy?name=moving_average") as response:
        page = response.read().decode()
        for text in [
            "Overview",
            "Backtest History",
            "Run Details",
            "history-body",
            "comparison",
        ]:
            assert text in page
