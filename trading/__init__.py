"""Neo uses NautilusTrader for data, execution, accounts and reporting."""

NAUTILUS_VERSION = "1.231.0"

from importlib.metadata import version

if version("nautilus_trader") != NAUTILUS_VERSION:
    raise ImportError(
        f"Install the tested nautilus_trader=={NAUTILUS_VERSION} environment from requirements-lock.txt."
    )
