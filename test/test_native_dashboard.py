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
