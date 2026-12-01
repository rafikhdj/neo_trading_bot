import asyncio
from unittest.mock import AsyncMock, Mock
import pandas as pd
import pytest
from nautilus_trader.model.data import Bar
from test.native_fixtures import history, instrument_for, native_data, select_data
from test.test_native_trading import native_catalog, offline
from trading.data import validate_frame, fetch_bars, catalog
from trading.__main__ import main


@pytest.mark.parametrize(
    "damage", ["duplicate", "off_grid", "nan", "bad_ohlc", "unordered", "unclosed"]
)
def test_import_validation(damage):
    frame = history()
    if damage == "duplicate":
        frame.loc[1, "timestamp"] = frame.timestamp.iloc[0]
    if damage == "off_grid":
        frame["timestamp"] += pd.Timedelta(seconds=1)
    if damage == "nan":
        frame.loc[0, "close"] = float("nan")
    if damage == "bad_ohlc":
        frame.loc[0, "high"] = 1
    if damage == "unordered":
        frame = frame.iloc[::-1]
    if damage == "unclosed":
        frame["timestamp"] = pd.date_range(
            pd.Timestamp.now(tz="UTC").ceil("5min"), periods=len(frame), freq="5min"
        )
    with pytest.raises(ValueError):
        validate_frame(frame, 5)


def test_sdk_open_timestamps_are_shifted_and_forming_bar_is_excluded(native_catalog):
    path, instrument = native_catalog
    frame = history().iloc[:4].copy()
    first = pd.Timestamp.now(tz="UTC").floor("5min") - pd.Timedelta(minutes=10)
    frame["timestamp"] = pd.date_range(first, periods=4, freq="5min")
    _, closed, _ = native_data(frame, instrument)
    raw = [
        Bar(
            b.bar_type,
            b.open,
            b.high,
            b.low,
            b.close,
            b.volume,
            b.ts_event - 300_000_000_000,
            b.ts_init + 3_600_000_000_000,  # simulated REST reception clock
        )
        for b in closed
    ]
    client = Mock(
        request_instruments=AsyncMock(return_value=[]),
        request_bars=AsyncMock(return_value=Bar.to_pyo3_list(raw)),
    )
    result = asyncio.run(
        fetch_bars(
            str(instrument.id),
            5,
            first.isoformat(),
            (first + pd.Timedelta(minutes=20)).isoformat(),
            path,
            client,
        )
    )
    assert result["rows"] == 2
    assert result["actual_start"] == first and result[
        "actual_end"
    ] == first + pd.Timedelta(minutes=10)
    assert not result["complete"]
    saved = catalog(path).bars(bar_types=[str(raw[0].bar_type)])[-2:]
    assert saved[-1].ts_event == int((first + pd.Timedelta(minutes=10)).value)
    assert all(b.ts_init == b.ts_event for b in saved)


def test_native_cli_redacts_unexpected_errors(monkeypatch, capsys, tmp_path):
    from trading import data

    monkeypatch.setattr(
        data, "catalog", Mock(side_effect=ValueError("SUPER_PRIVATE_FAKE_SECRET"))
    )
    assert main(["market-data", "inventory", "--catalog", str(tmp_path)]) == 1
    assert "SUPER_PRIVATE_FAKE_SECRET" not in capsys.readouterr().err


def test_native_public_client_does_not_inherit_credentials(monkeypatch):
    from nautilus_trader.core import nautilus_pyo3

    monkeypatch.setenv("KRAKEN_SPOT_API_KEY", "FAKE_AMBIENT_KEY")
    monkeypatch.setenv("KRAKEN_SPOT_API_SECRET", "ZmFrZQ==")
    client = nautilus_pyo3.KrakenSpotHttpClient(api_key="", api_secret="")
    assert client.api_key in {"", None}


def test_native_market_metadata_supplements_cost_and_margin(tmp_path):
    from nautilus_trader.core import nautilus_pyo3
    from nautilus_trader.model.instruments import CurrencyPair
    from trading.data import instruments
    from trading.backtesting import research_config, validate_run

    native = nautilus_pyo3.CurrencyPair.from_dict(
        CurrencyPair.to_dict(instrument_for())
    )
    client = Mock(request_instruments=AsyncMock(return_value=[native]))
    metadata = {
        "XBTEUR": {
            "costmin": ".45",
            "leverage_buy": [2, 3],
            "leverage_sell": [2, 3],
            "margin_call": 80,
            "margin_stop": 40,
            "status": "online",
        }
    }
    values = asyncio.run(instruments(tmp_path / "catalog", client, metadata))
    assert values[0].min_notional.as_double() == 0.45
    assert float(values[0].margin_init) == 1 and float(values[0].margin_maint) == 0.8
    config = research_config(
        "moving_average",
        str(values[0].id),
        path=tmp_path / "catalog",
        account_type="MARGIN",
        leverage=2,
    )
    validate_run(config)
    with pytest.raises(ValueError):
        validate_run(
            research_config(
                "moving_average",
                str(values[0].id),
                path=tmp_path / "catalog",
                account_type="MARGIN",
                leverage=2.5,
            )
        )
