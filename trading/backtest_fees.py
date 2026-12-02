"""Recorded maker/taker assumptions for the offline Kraken research runner."""

from decimal import Decimal

from nautilus_trader.backtest.config import FeeModelConfig, ImportableFeeModelConfig

# Kraken Pro standard spot tier 1 observed on 2026-12-02. Do not extrapolate
# to other pairs: special schedules exist, and public AssetPairs can omit fees.
KRAKEN_SPOT_TIER_1 = frozenset({"BTC/EUR.KRAKEN", "ETH/EUR.KRAKEN"})
KRAKEN_FEE_SOURCE = "https://www.kraken.com/pro/fees (spot tier 1, 2026-12-02)"
FEE_CONFIG_PATH = "trading.backtest_fees:RecordedSpotFeeConfig"


class RecordedSpotFeeConfig(FeeModelConfig, frozen=True):
    """Rates that the research node attaches to its in-memory instrument."""

    instrument_id: str
    maker_fee: str
    taker_fee: str
    source: str


def recorded_spot_fees(instrument):
    from .storage import ConfigurationError

    key = str(instrument.id)
    maker, taker = instrument.maker_fee, instrument.taker_fee
    if taker > 0:
        source = "Catalog instrument snapshot"
    elif maker == taker == 0 and key in KRAKEN_SPOT_TIER_1:
        maker, taker = Decimal("0.0040"), Decimal("0.0080")
        source = KRAKEN_FEE_SOURCE
    else:
        raise ConfigurationError(
            f"Frais maker/taker Kraken indisponibles pour {key}. "
            "Renseigner une commission fixe explicite ou importer un instrument avec des frais."
        )
    return ImportableFeeModelConfig(
        fee_model_path="nautilus_trader.backtest.models:MakerTakerFeeModel",
        config_path=FEE_CONFIG_PATH,
        config={
            "instrument_id": key,
            "maker_fee": str(maker),
            "taker_fee": str(taker),
            "source": source,
        },
    )
