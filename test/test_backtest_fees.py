"""Research fees are explicit, reproducible, and applied by native Nautilus."""

from decimal import Decimal
import json

import pytest
from nautilus_trader.model.instruments import CurrencyPair

from test.test_native_trading import native_catalog as native_catalog, offline as offline
from trading.backtesting import execute, research_config
from trading.data import catalog, get_instrument


def write_rates(path, instrument, maker="0", taker="0", **options):
    definition = CurrencyPair.to_dict(instrument)
    definition.update(
        maker_fee=maker,
        taker_fee=taker,
        ts_init=instrument.ts_init + 1,
        ts_event=instrument.ts_event + 1,
        **options,
    )
    updated = CurrencyPair.from_dict(definition)
    catalog(path).write_data([updated])
    return updated


def test_zero_catalog_rates_use_saved_kraken_tier_and_reconcile(native_catalog, tmp_path):
    path, original = native_catalog
    zero = write_rates(path, original)
    key = str(zero.id)
    config = research_config("moving_average", key, path=path, position_size=1)
    result = execute(config, tmp_path / "run", tearsheet=False)
    fee_config = result["config"]["venues"][0]["fee_model"]["config"]
    assert Decimal(fee_config["maker_fee"]) == Decimal(".004")
    assert Decimal(fee_config["taker_fee"]) == Decimal(".008")
    assert "kraken.com/pro/fees" in fee_config["source"]
    assert get_instrument(key, path).taker_fee == 0
    effective = next(i for i in result["instruments"] if i["id"] == key)
    assert Decimal(effective["taker_fee"]) == Decimal(".008")
    fills = result["reports"]["fills"]
    assert {f["order_side"] for f in fills} == {"BUY", "SELL"}
    fees = [Decimal(f["commission"].split()[0]) for f in fills]
    for fill, fee in zip(fills, fees, strict=True):
        expected = Decimal(fill["last_qty"]) * Decimal(fill["last_px"]) * Decimal(".008")
        assert fee == pytest.approx(expected, abs=Decimal(".0051"))
    metrics = result["metrics"]
    assert metrics["commissions"]["EUR"] == pytest.approx(float(sum(fees)))
    assert metrics["gross_pnl_before_commissions"] - float(sum(fees)) == pytest.approx(
        metrics["net_pnl"]
    )

    # Replaying the saved configuration keeps its rates after a catalog refresh.
    write_rates(path, zero, maker=".001", taker=".002")
    fresh = research_config("moving_average", key, path=path)
    assert Decimal(fresh.venues[0].fee_model.config["taker_fee"]) == Decimal(".002")
    saved = json.loads((tmp_path / "run" / "config.json").read_text())
    replay = execute(saved, tmp_path / "replay", tearsheet=False)
    assert replay["metrics"] == metrics


def test_catalog_rates_and_fixed_fee_are_not_overridden(native_catalog, tmp_path):
    path, instrument = native_catalog
    key = str(instrument.id)
    config = research_config("moving_average", key, path=path)
    assert Decimal(config.venues[0].fee_model.config["taker_fee"]) == instrument.taker_fee
    assert config.venues[0].fee_model.config["source"] == "Catalog instrument snapshot"

    write_rates(path, instrument)
    config = research_config("moving_average", key, path=path, commission=".04 EUR")
    result = execute(config, tmp_path / "fixed", tearsheet=False)
    assert result["metrics"]["fills"] == 2
    assert result["metrics"]["commissions"]["EUR"] == pytest.approx(.08)
    assert get_instrument(key, path).taker_fee == 0


def test_other_kraken_pair_without_known_rates_requires_a_fee(native_catalog):
    path, instrument = native_catalog
    other = write_rates(path, instrument, id="SOL/EUR.KRAKEN", raw_symbol="SOLEUR", base_currency="SOL")
    with pytest.raises(ValueError, match="Frais maker/taker Kraken indisponibles"):
        research_config("moving_average", str(other.id), path=path)
    config = research_config("moving_average", str(other.id), path=path, commission=".04 EUR")
    assert config.venues[0].fee_model.config["commission"] == ".04 EUR"
