"""Native Nautilus data, backtests and supervised sessions. Live is never auto-enabled."""

from .storage import ConfigurationError
import argparse
import asyncio
import json
from pathlib import Path
import sys

from .storage import clean, ROOT


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    data = commands.add_parser("market-data")
    data.add_argument("action", choices=["instruments", "inventory", "import", "fetch"])
    data.add_argument("--catalog", type=Path, default=ROOT / "catalog")
    data.add_argument("--instrument")
    data.add_argument(
        "--pairs",
        nargs="+",
        help="Optional Kraken REST pair names for instrument discovery",
    )
    data.add_argument("--input", type=Path)
    data.add_argument("--minutes", type=int, default=5)
    data.add_argument("--start")
    data.add_argument("--end")
    backtest = commands.add_parser("backtest")
    backtest.add_argument(
        "--native-config",
        type=Path,
        help="Trusted local Nautilus BacktestRunConfig JSON; permits native strategy import paths",
    )
    backtest.add_argument("--strategy")
    backtest.add_argument("--instrument")
    backtest.add_argument("--params", type=json.loads, default={})
    backtest.add_argument("--catalog", type=Path, default=ROOT / "catalog")
    backtest.add_argument("--minutes", type=int, default=5)
    backtest.add_argument("--capital", type=float, default=50)
    backtest.add_argument("--position-size", type=float, default=0.1)
    backtest.add_argument("--account-type", choices=["CASH", "MARGIN"], default="CASH")
    backtest.add_argument("--leverage", type=float, default=1)
    backtest.add_argument("--slippage-probability", type=float, default=0)
    backtest.add_argument(
        "--commission", help="Optional native FixedFeeModel amount, e.g. 0.01 ZEUR"
    )
    backtest.add_argument("--start")
    backtest.add_argument("--end")
    backtest.add_argument("--output", type=Path)
    backtest.add_argument("--no-tearsheet", action="store_true")
    backtest.add_argument("--allow-gaps", action="store_true", help="Recorded exception permitting missing bars, not invalid data")
    session = commands.add_parser("session")
    session.add_argument(
        "action",
        choices=["create", "launch", "activate", "pause", "stop", "kill", "status"],
    )
    session.add_argument("--id")
    session.add_argument(
        "--config",
        type=Path,
        help="Session profile without credentials; always starts disabled",
    )
    session.add_argument("--confirm-live")
    session.add_argument("--sessions", type=Path, default=ROOT / "sessions")
    worker = commands.add_parser("worker", help=argparse.SUPPRESS)
    worker.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "market-data":
            from .data import instruments, catalog, import_parquet, fetch_bars

            if args.action == "instruments":
                values = asyncio.run(instruments(args.catalog, pairs=args.pairs))
                result = {"instruments": [str(i.id) for i in values]}
            elif args.action == "inventory":
                result = {
                    "instruments": sorted(
                        {str(i.id) for i in catalog(args.catalog).instruments()}
                    )
                }
            elif args.action == "import":
                if not args.input or not args.instrument:
                    raise ConfigurationError("--input and --instrument required.")
                result = import_parquet(
                    args.input, args.instrument, args.minutes, args.catalog
                )
            else:
                if not args.instrument or not args.start or not args.end:
                    raise ConfigurationError("--instrument, --start, --end required.")
                result = asyncio.run(
                    fetch_bars(
                        args.instrument,
                        args.minutes,
                        args.start,
                        args.end,
                        args.catalog,
                    )
                )
        elif args.command == "backtest":
            from .backtesting import research_config, execute

            if args.native_config:
                config = json.loads(args.native_config.read_text())
            else:
                if not args.strategy or not args.instrument:
                    raise ConfigurationError(
                        "--strategy and --instrument required, or --native-config."
                    )
                config = research_config(
                    args.strategy,
                    args.instrument,
                    args.minutes,
                    args.params,
                    args.capital,
                    args.position_size,
                    args.start,
                    args.end,
                    args.catalog,
                    args.account_type,
                    args.leverage,
                    slippage_probability=args.slippage_probability,
                    commission=args.commission,
                )
            result = execute(config, args.output, tearsheet=not args.no_tearsheet, allow_gaps=args.allow_gaps)
        elif args.command == "session":
            from .sessions import Sessions

            manager = Sessions(args.sessions)
            if args.action == "status":
                result = manager.snapshot()
            elif args.action == "create":
                if not args.config:
                    raise ConfigurationError("--config required.")
                result = {
                    "id": manager.create(**json.loads(args.config.read_text())),
                    "status": "stopped",
                }
            else:
                if args.action == "launch":
                    result = {"pid": manager.launch(args.id), "enabled": False}
                elif args.action == "kill":
                    manager.kill(args.id)
                    result = {"kill_switch": True, "liquidation": False}
                else:
                    manager.command(args.id, args.action, args.confirm_live)
                    result = {"requested": args.action, "confirmed": False}
        else:
            from .runtime import worker

            asyncio.run(
                worker(
                    json.loads((args.directory / "config.json").read_text()),
                    args.directory,
                )
            )
            return 0
        print(json.dumps(clean(result), ensure_ascii=False, allow_nan=False))
        return 0
    except Exception as error:
        # No raw broker errors/config/tracebacks: secrets must not reach logs.
        print(
            json.dumps(
                {
                    "status": "error",
                    "type": type(error).__name__,
                    "message": str(error)
                    if isinstance(error, (ConfigurationError, FileExistsError))
                    else "Native command failed; inspect configuration, local storage and connectivity.",
                }
            ),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
