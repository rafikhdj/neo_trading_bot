"""Local dashboard over native experiments and supervised Nautilus nodes."""

import argparse
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import urlsplit, parse_qs
from uuid import uuid4

from strategies import get_strategies
from dashboard.research_lab_http import ResearchLabHTTP
from dashboard.strategy_notes import strategy_definition
from trading.backtesting import research_config, execute
from trading.data import CATALOG, catalog, get_instrument
from trading.sessions import Sessions
from trading.reporting import overview
from trading.storage import ROOT as RUNTIME, clean, ConfigurationError

ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG = {
    "capital": 50.0,
    "position_size": 0.1,
    "minutes": 5,
    "parameters": {},
    "slippage_probability": 0.0,
    "commission": None,
    "allow_gaps": False,
}


class BacktestApp:
    def __init__(self, path=RUNTIME, catalog_path=CATALOG, research_data=None):
        self.path, self.catalog_path = Path(path), Path(catalog_path)
        self.sessions = Sessions(self.path / "sessions")
        self.research_lab = ResearchLabHTTP(research_data)
        self.lock = Lock()
        self.running = False
        self.rows = {}
        self.config = DEFAULT_CONFIG.copy()

    def experiments(self):
        result = []
        for path in sorted(
            self.path.glob("experiments/*/overview.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        ):
            try:
                entry = json.loads(path.read_text())
                if entry.get("status") == "running" and entry.get("owner_pid"):
                    import os

                    try:
                        os.kill(entry["owner_pid"], 0)
                    except ProcessLookupError:
                        from trading.storage import atomic_json
                        from trading.experiments import save_artifacts

                        entry.update(
                            status="failed",
                            error={
                                "type": "InterruptedRun",
                                "message": "Backtest process stopped before a final result; no automatic replay.",
                            },
                        )
                        atomic_json(path.with_name("error.json"), entry)
                        save_artifacts(entry, path.parent)
                        atomic_json(path, entry)
                result.append(entry)
            except (OSError, ValueError):
                continue
        return result

    def snapshot(self):
        with self.lock:
            rows = deepcopy(self.rows)
            running, config = self.running, deepcopy(self.config)
        experiments = self.experiments()
        for experiment in experiments:
            for strategy in (
                experiment.get("config", {}).get("engine", {}).get("strategies", [])
            ):
                key = strategy.get("config", {}).get("strategy_name")
                if key and key not in rows:
                    rows[key] = (
                        {"status": "done", "result": experiment}
                        if experiment["status"] == "completed"
                        else {
                            "status": "error",
                            "error": experiment.get("error", {}).get(
                                "message", "Native run failed."
                            ),
                        }
                    )
        for key, spec in get_strategies().items():
            rows.setdefault(key, {"status": "idle"})
            rows[key].update(
                name=spec["name"],
                description=spec["description"],
                definition=strategy_definition(key, spec),
            )
        return {
            "engine": "nautilus_trader",
            "running": running,
            "config": config,
            "strategies": rows,
            "experiments": experiments,
        }

    def markets(self):
        latest = {}
        for instrument in catalog(self.catalog_path).instruments():
            key = str(instrument.id)
            if key not in latest or latest[key].ts_init < instrument.ts_init:
                latest[key] = instrument
        return [
            {
                "id": k,
                "venue": str(i.id.venue),
                "base": str(i.base_currency),
                "quote": str(i.quote_currency),
                "min_quantity": str(i.min_quantity),
                "min_notional": str(i.min_notional),
                "price_increment": str(i.price_increment),
            }
            for k, i in sorted(latest.items())
        ]

    def start(self, options):
        instrument_id = options.get("instrument_id")
        instrument = get_instrument(instrument_id, self.catalog_path)
        if options.get("exchange", str(instrument.id.venue)) != str(
            instrument.id.venue
        ):
            raise ConfigurationError(
                "L’exchange sélectionné ne correspond pas à l’instrument."
            )
        if not isinstance(options.get("allow_gaps", False), bool):
            raise ConfigurationError(
                "La dérogation de données doit être un booléen explicite."
            )
        name = options.get("strategy")
        specs = get_strategies()
        if name not in specs and name != "all":
            raise ConfigurationError("Choisir une stratégie existante.")
        names = list(specs) if name == "all" else [name]
        config = {
            **DEFAULT_CONFIG,
            **{k: options[k] for k in DEFAULT_CONFIG if k in options},
            "instrument_id": instrument_id,
            "start": options.get("start"),
            "end": options.get("end"),
        }
        for key in names:
            research_config(
                key,
                instrument_id,
                config["minutes"],
                config["parameters"],
                config["capital"],
                config["position_size"],
                config["start"],
                config["end"],
                self.catalog_path,
                slippage_probability=config["slippage_probability"],
                commission=config["commission"],
            )
        with self.lock:
            if self.running:
                return False
            self.running = True
            self.config = config
            for key in names:
                self.rows[key] = {"status": "pending"}
        Thread(target=self.run, args=(names, config), daemon=True).start()
        return True

    def run(self, names, config):
        try:
            for key in names:
                output = self.path / "experiments" / uuid4().hex
                with self.lock:
                    self.rows[key] = {"status": "running"}
                try:
                    native = research_config(
                        key,
                        config["instrument_id"],
                        config["minutes"],
                        config["parameters"],
                        config["capital"],
                        config["position_size"],
                        config["start"],
                        config["end"],
                        self.catalog_path,
                        slippage_probability=config["slippage_probability"],
                        commission=config["commission"],
                    )
                    result = execute(
                        native,
                        output,
                        allow_gaps=config.get("allow_gaps", False),
                    )
                    with self.lock:
                        self.rows[key] = {"status": "done", "result": overview(result)}
                except Exception as error:
                    failure_path = output / "error.json"
                    failure = (
                        json.loads(failure_path.read_text())
                        if failure_path.is_file()
                        else None
                    )
                    with self.lock:
                        self.rows[key] = {
                            "status": "error",
                            "error": failure["error"]["message"]
                            if failure
                            else f"Backtest natif interrompu ({type(error).__name__}) ; vérifier période, données et paramètres.",
                            "result": failure,
                        }
        finally:
            with self.lock:
                self.running = False

    def paper(self):
        return {
            key: value
            for key, value in self.sessions.snapshot().items()
            if value.get("config", {}).get("mode") == "paper"
        }

    def live(self):
        return {
            key: value
            for key, value in self.sessions.snapshot().items()
            if value.get("config", {}).get("mode") == "live"
        }

    def create_paper(self, options):
        key = self.sessions.create(
            options["strategy"],
            options["instrument_id"],
            catalog=self.catalog_path,
            minutes=options.get("minutes", 5),
            parameters=options.get("parameters", {}),
            capital=options.get("capital", 50),
            position_size=options.get("position_size", 0.1),
            redis_port=options.get("redis_port", 6379),
        )
        self.sessions.launch(key)
        return key


def handler_for(app):
    class Handler(BaseHTTPRequestHandler):
        def handle(self):
            try:
                super().handle()
            except (ConnectionResetError, BrokenPipeError):
                # A closed browser tab or canceled fetch is not a server failure.
                self.close_connection = True

        def send(self, status, payload, content_type="application/json"):
            body = (
                json.dumps(clean(payload), ensure_ascii=False, allow_nan=False).encode()
                if content_type == "application/json"
                else payload
            )
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urlsplit(self.path)
            if app.research_lab.serve(self, parsed):
                return
            routes = {
                "/api/results": app.snapshot,
                "/api/markets": app.markets,
                "/api/paper": app.paper,
                "/api/live": app.live,
            }
            if parsed.path in routes:
                payload = routes[parsed.path]()
                if parsed.path in {"/api/paper", "/api/live"}:
                    key = parse_qs(parsed.query).get("id", [None])[0]
                    payload = {k: v for k, v in payload.items() if not key or k == key}
                    if not key:
                        payload = {
                            k: {
                                field: value
                                for field, value in v.items()
                                if field not in {"reports", "bars", "equity_curve"}
                            }
                            for k, v in payload.items()
                        }
                self.send(200, payload)
                return
            if parsed.path == "/api/export":
                import re
                from trading.experiments import export_zip

                query = parse_qs(parsed.query)
                key = query.get("id", [""])[0]
                directory = app.path / "experiments" / key
                if (
                    not re.fullmatch("[a-f0-9]{32}", key)
                    or not (directory / "config.json").is_file()
                ):
                    self.send(404, {"error": "Expérience introuvable"})
                    return
                try:
                    payload = export_zip(
                        directory, query.get("market_data", ["0"])[0] == "1"
                    )
                except ConfigurationError as error:
                    self.send(400, {"error": str(error)})
                    return
                self.send(200, payload, "application/zip")
                return
            if parsed.path == "/api/experiment":
                key = parse_qs(parsed.query).get("id", [""])[0]
                import re

                target = app.path / "experiments" / key / "result.json"
                if not target.is_file():
                    target = target.with_name("error.json")
                found = (
                    json.loads(target.read_text())
                    if re.fullmatch("[a-f0-9]{32}", key) and target.is_file()
                    else None
                )
                self.send(
                    200 if found else 404, found or {"error": "Expérience introuvable"}
                )
                return
            if parsed.path.startswith("/reports/"):
                parts = parsed.path.split("/")
                import re

                if (
                    len(parts) == 4
                    and re.fullmatch("[a-f0-9]{32}", parts[2])
                    and (
                        parts[3] == "tearsheet.html"
                        or re.fullmatch(r"[a-zA-Z0-9_]{1,60}\.csv", parts[3])
                    )
                ):
                    report = app.path / "experiments" / parts[2] / parts[3]
                    if report.is_file():
                        self.send(
                            200,
                            report.read_bytes(),
                            ("text/html" if parts[3].endswith(".html") else "text/csv")
                            + "; charset=utf-8",
                        )
                        return
            if parsed.path == "/plotly.js":
                from plotly.offline import get_plotlyjs

                self.send(
                    200, get_plotlyjs().encode(), "text/javascript; charset=utf-8"
                )
                return
            pages = {
                "/": "index.html",
                "/backtests": "backtests.html",
                "/research-lab": "research-lab.html",
                "/paper": "paper.html",
                "/live": "live.html",
                "/strategy": "strategy.html",
            }
            filename = pages.get(parsed.path, parsed.path.removeprefix("/"))
            allowed = {
                p.name for p in ROOT.iterdir() if p.suffix in {".js", ".css", ".html"}
            }
            if filename in allowed:
                kind = (
                    "text/javascript"
                    if filename.endswith(".js")
                    else "text/css"
                    if filename.endswith(".css")
                    else "text/html"
                )
                self.send(200, (ROOT / filename).read_bytes(), kind + "; charset=utf-8")
                return
            self.send(404, {"error": "Page introuvable"})

        def do_POST(self):
            host = self.headers.get("Host", "")
            if host.split(":")[0] not in {"localhost", "127.0.0.1"} or (
                self.headers.get("Origin")
                and self.headers["Origin"] != f"http://{host}"
            ):
                self.send(403, {"error": "Origine refusée"})
                return
            if self.path not in {
                "/api/run",
                "/api/paper/create",
                "/api/paper/launch",
                "/api/paper/activate",
                "/api/paper/pause",
                "/api/paper/stop",
                "/api/paper/kill",
            }:
                self.send(404, {"error": "Route introuvable ; aucune action live HTTP"})
                return
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= 32768:
                    raise ConfigurationError("Requête invalide")
                options = json.loads(self.rfile.read(size))
                if not isinstance(options, dict):
                    raise ConfigurationError("Configuration invalide")
                if self.path == "/api/run":
                    started = app.start(options)
                    self.send(202 if started else 409, {"started": started})
                elif self.path == "/api/paper/create":
                    self.send(202, {"id": app.create_paper(options), "enabled": False})
                else:
                    key = options.get("id")
                    if key not in app.paper():
                        raise ConfigurationError(
                            "Session paper introuvable ; live non modifiable depuis le dashboard"
                        )
                    action = self.path.rsplit("/", 1)[1]
                    if action == "launch":
                        app.sessions.launch(key)
                    elif action == "kill":
                        app.sessions.kill(key)
                    else:
                        app.sessions.command(key, action)
                    self.send(202, {"requested": action, "confirmed": False})
            except (ValueError, TypeError, KeyError) as error:
                self.send(
                    400,
                    {
                        "error": str(error)
                        if isinstance(error, ConfigurationError)
                        else "Configuration native invalide."
                    },
                )
            except Exception:
                self.send(
                    500,
                    {
                        "error": "Action interrompue ; vérifier le stockage et la configuration locale."
                    },
                )

        def log_message(self, *args):
            pass

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(BacktestApp()))
    print(f"Dashboard Nautilus : http://127.0.0.1:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
