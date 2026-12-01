"""Structured individual experiments over the native runner (schema 2)."""

from trading.backtesting import research_config, execute


def run_experiment(
    strategy,
    parameters=None,
    *,
    instrument_id,
    minutes=5,
    start=None,
    end=None,
    catalog_path=None,
    output=None,
    allow_gaps=False,
    **options,
):
    settings = dict(start=start, end=end, **options)
    if catalog_path is not None:
        settings["path"] = catalog_path
    try:
        config = research_config(
            strategy, instrument_id, minutes, parameters, **settings
        )
        return {"schema_version": 2, **execute(config, output, allow_gaps=allow_gaps)}
    except Exception as error:
        return {
            "schema_version": 2,
            "status": "error",
            "error": {
                "type": type(error).__name__,
                "message": "Native backtest failed; verify instrument, data period and parameters.",
            },
        }
