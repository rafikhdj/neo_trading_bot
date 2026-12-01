"""Process supervision only. Nautilus owns every order, position and account."""

from .storage import ConfigurationError
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4

import pandas as pd
from strategies import get_strategies
from .data import CATALOG, bar_type, get_instrument
from .storage import ROOT, atomic_json
from .strategy import SignalConfig, SignalStrategy


class Sessions:
    def __init__(self, path=None):
        self.path = Path(path or ROOT / "sessions")
        self.children = {}

    def directory(self, key):
        if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
            raise ConfigurationError("Invalid session id.")
        directory = self.path / key
        if not (directory / "config.json").is_file():
            raise ConfigurationError("Session not found.")
        return directory

    def create(
        self,
        strategy,
        instrument_id,
        *,
        mode="paper",
        minutes=5,
        parameters=None,
        catalog=CATALOG,
        **options,
    ):
        allowed = {
            "capital",
            "position_size",
            "max_order_notional",
            "max_capital",
            "max_daily_loss",
            "max_drawdown",
            "max_data_age_seconds",
            "redis_port",
        }
        if set(options) - allowed or mode not in {"paper", "live"}:
            raise ConfigurationError("Unsupported session configuration.")
        instrument = get_instrument(instrument_id, catalog)
        if str(instrument.id.venue) != "KRAKEN":
            raise ConfigurationError(
                "Paper/live integration is Kraken Spot only; other venues remain offline research."
            )
        SignalStrategy(
            SignalConfig(
                strategy_name=strategy,
                bar_type=str(bar_type(instrument.id, minutes)),
                parameters=parameters or {},
                real_time=True,
                enabled=False,
                **{
                    k: v
                    for k, v in options.items()
                    if k not in {"capital", "redis_port"}
                },
            )
        )
        capital = float(options.get("capital", 50))
        if not 0 < capital <= 1e9:
            raise ConfigurationError("Invalid simulation capital.")
        key = uuid4().hex
        profile = {
            "strategy": strategy,
            "strategy_hash": get_strategies()[strategy]["source_hash"],
            "instrument_id": str(instrument_id),
            "exchange": "KRAKEN",
            "mode": mode,
            "minutes": minutes,
            "quote_currency": str(instrument.quote_currency),
            "parameters": parameters or {},
            "catalog": str(Path(catalog).resolve()),
            **options,
        }
        atomic_json(self.path / key / "config.json", profile)
        atomic_json(
            self.path / key / "status.json",
            {"status": "stopped", "mode": mode, "engine": "nautilus_trader"},
        )
        return key

    def snapshot(self):
        result = {}
        for path in sorted(self.path.glob("*/config.json")):
            try:
                profile = json.loads(path.read_text())
                status = json.loads(path.with_name("status.json").read_text())
                if status.get("status") in {"running", "paused", "starting"}:
                    stamp = status.get("updated_at")
                    if (
                        not stamp
                        or (
                            pd.Timestamp.now(tz="UTC") - pd.Timestamp(stamp)
                        ).total_seconds()
                        > 5
                    ):
                        status = {
                            **status,
                            "status": "unavailable",
                            "connected": False,
                            "reason": "Worker heartbeat absent; activity is not assumed.",
                        }
                result[path.parent.name] = {**status, "config": profile}
            except (OSError, ValueError):
                result[path.parent.name] = {
                    "status": "unavailable",
                    "reason": "Unreadable session metadata.",
                }
        return result

    def launch(self, key):
        directory = self.directory(key)
        state = self.snapshot()[key]
        if state["status"] in {"running", "paused", "starting"}:
            raise ConfigurationError("Session already running.")
        directory.joinpath("command.json").unlink(missing_ok=True)
        atomic_json(
            directory / "status.json",
            {"status": "starting", "updated_at": pd.Timestamp.now(tz="UTC")},
        )
        env = os.environ.copy()
        if state["config"]["mode"] == "paper":
            env = {k: v for k, v in env.items() if not k.startswith("KRAKEN_")}
        # No shell, no imported secrets, no automatic activation.
        with (directory / "worker.log").open("ab") as log:
            child = subprocess.Popen(
                [sys.executable, "-m", "trading", "worker", str(directory.resolve())],
                cwd=Path(__file__).resolve().parents[1],
                env=env,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
        self.children[key] = child
        return child.pid

    def command(self, key, action, confirmation=None):
        directory = self.directory(key)
        if action not in {"activate", "pause", "stop"}:
            raise ConfigurationError("Invalid command.")
        snapshot = self.snapshot()[key]
        if snapshot["status"] in {"unavailable", "stopped", "blocked"}:
            raise ConfigurationError("Session is not running; launch it first.")
        if (
            action == "activate"
            and snapshot["config"]["mode"] == "live"
            and confirmation != f"ENABLE LIVE {key}"
        ):
            raise ConfigurationError(
                "Explicit live confirmation required. No activation performed."
            )
        atomic_json(
            directory / "command.json", {"action": action, "confirmation": confirmation}
        )

    def kill(self, key):
        self.directory(key).joinpath("kill").touch()
