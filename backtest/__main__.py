"""Compatibility command; all execution is native NautilusTrader."""

import sys
from trading.__main__ import main as native_main


def main(argv=None):
    return native_main(["backtest", *(sys.argv[1:] if argv is None else argv)])


if __name__ == "__main__":
    raise SystemExit(main())
