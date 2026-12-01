"""Comparaison hors ligne : événements/rapports natifs, ancien moteur conservé."""
from decimal import Decimal
from importlib.metadata import version
import json
import math
from pathlib import Path
import platform
from statistics import median
from time import perf_counter

import numpy as np
import pandas as pd
from nautilus_trader.backtest.config import BacktestEngineConfig
from nautilus_trader.backtest.engine import BacktestEngine
from nautilus_trader.config import LoggingConfig
from nautilus_trader.model.currencies import BTC, EUR
from nautilus_trader.model.enums import AccountType, OmsType
from nautilus_trader.model.identifiers import Venue
from nautilus_trader.model.objects import Money
from nautilus_trader.persistence.catalog import ParquetDataCatalog

from backtest.report import DEFAULT_CONFIG, run_strategy
from backtest.metrics import calculate_max_drawdown, calculate_win_rate
from strategies import get_strategies
from . import VERSION
from .data import STEP, fingerprint, instrument_for, native_data, select_data
from .strategy import MovingAveragePOC


def clean(value):
    if isinstance(value, dict):
        return {str(k):clean(v) for k,v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, (float, np.floating)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, np.integer):
        return int(value)
    if value is None or isinstance(value, (str, int, bool)):
        return value
    return str(value)


def metrics(curve, trades, capital):
    equity = np.array([p['equity'] for p in curve],dtype=float)
    if not np.isfinite(equity).all() or (equity <= 0).any():
        raise ValueError('Equity non positive/non finie.')
    returns = np.diff(equity)/equity[:-1]
    std = float(returns.std(ddof=1)) if len(returns) > 1 else 0
    return {'final_equity':float(equity[-1]),'pnl':float(equity[-1]-capital),
        'return':float(equity[-1]/capital-1), 'sharpe_ratio':float(returns.mean()/std*math.sqrt(365*24*12)) if std > 0 else None,
        'max_drawdown':float(calculate_max_drawdown(equity.tolist())['max_drawdown']),
        'trade_count':len(trades),'closed_trades':sum(t['side']=='SELL' for t in trades),
        'win_rate':float(calculate_win_rate(trades)), 'fees':sum(t['fee'] for t in trades)}


def run_native(frame, rules, settings, output=None):
    started = perf_counter()
    instrument = instrument_for(rules,settings['fee_rate'])
    bar_type,bars,quotes = native_data(frame,instrument,settings['slippage_rate'])
    engine = BacktestEngine(BacktestEngineConfig(logging=LoggingConfig(bypass_logging=True)))
    try:
        engine.add_venue(Venue('KRAKEN'),OmsType.NETTING,AccountType.CASH,
            [Money(settings['capital'],EUR),Money(0,BTC)], bar_execution=False,
            trade_execution=False, allow_cash_borrowing=False)
        engine.add_instrument(instrument)
        # Tri Python stable documenté dans l'implémentation v1.231.0 : à égalité,
        # clôture du précédent Bar avant le QuoteTick d'ouverture suivante.
        engine.add_data(bars)
        engine.add_data(quotes)
        strategy = MovingAveragePOC(instrument,bar_type,frame,settings,rules)
        engine.add_strategy(strategy)
        setup_seconds = perf_counter()-started
        started = perf_counter()
        engine.run()
        run_seconds = perf_counter()-started
        account = engine.cache.account_for_venue(Venue('KRAKEN'))
        result = {'metrics':metrics(strategy.curve,strategy.trades,settings['capital']),
            'trades':strategy.trades,'equity_curve':strategy.curve,'rejections':strategy.rejections,
            'balances':{'EUR':str(account.balance_total(EUR)), 'BTC':str(account.balance_total(BTC))},
            'native_statistics':{'returns':clean(engine.get_result().stats_returns), 'pnls':clean(engine.get_result().stats_pnls)},
            'timings':{'setup_conversion_s':setup_seconds,'engine_run_s':run_seconds}}
        if output is not None:
            started = perf_counter()
            output = Path(output)
            reports = {'orders':engine.trader.generate_orders_report(),
                'order_fills':engine.trader.generate_order_fills_report(),
                'fills':engine.trader.generate_fills_report(),
                'positions':engine.trader.generate_positions_report(),
                'account':engine.trader.generate_account_report(Venue('KRAKEN'))}
            for name,report in reports.items():
                report.to_csv(output/f'nautilus_{name}.csv')
            catalog = ParquetDataCatalog(str(output/'catalog'))
            catalog.write_data([instrument])
            catalog.write_data(bars)
            catalog.write_data(quotes)
            result['timings']['native_reports_and_catalog_s'] = perf_counter()-started
        return clean(result)
    finally:
        engine.dispose()


def compare(data, rules, *, start=None, end=None, capital=50., fee_rate=.0025,
            slippage_rate=.001, position_size=.1, short_window=10, long_window=30,
            repeats=3, output=None):
    if version('nautilus_trader') != VERSION:
        raise ValueError(f'Ce POC exige nautilus_trader=={VERSION}.')
    for value in (capital,fee_rate,slippage_rate,position_size):
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
            raise ValueError('Paramètres financiers finis attendus.')
    if capital <= 0 or not 0 <= fee_rate < 1 or not 0 <= slippage_rate < 1 or not 0 < position_size <= 1:
        raise ValueError('Paramètres financiers hors limites.')
    if Decimal(str(capital)).quantize(Decimal('.01')) != Decimal(str(capital)):
        raise ValueError('Capital EUR représentable au centime requis.')
    if type(short_window) is not int or type(long_window) is not int or not 0 < short_window < long_window:
        raise ValueError('Fenêtres entières : 0 < short < long.')
    if type(repeats) is not int or not 1 <= repeats <= 10:
        raise ValueError('repeats entre 1 et 10.')
    frame = select_data(data,start,end)
    if len(frame) < long_window+1:
        raise ValueError('Historique trop court pour amorce et open suivant.')
    settings = {**DEFAULT_CONFIG,'capital':capital,'fee_rate':fee_rate,'slippage_rate':slippage_rate,
                'position_size':position_size,'short_window':short_window,'long_window':long_window,'market_rules':dict(rules)}
    instrument_for(rules,fee_rate)  # Validation des règles avant toute création de résultat.
    if output is not None:
        output = Path(output)
        output.mkdir(parents=True,exist_ok=False)  # Ne jamais écraser une expérience existante.
    from functools import partial
    spec = get_strategies()['moving_average']
    spec = {**spec,'warmup':long_window,'function':partial(spec['function'],short_window=short_window,long_window=long_window)}
    timings = []
    for index in range(repeats):
        started = perf_counter()
        old = run_strategy(spec,frame,settings)
        old_seconds = perf_counter()-started
        native = run_native(frame,rules,settings,output if index == repeats-1 else None)
        timings.append({'legacy_engine_and_summary_s':old_seconds,**native['timings']})
    legacy = {'metrics':metrics(old['equity_curve'],old['trades'],capital),
              'trades':old['trades'],'equity_curve':old['equity_curve'],'rejections':old['rejected_orders']}
    # Même convention d'horodatage des exécutions, même grille d'equity pour comparaison.
    for trade in legacy['trades']:
        trade['timestamp'] = pd.Timestamp(trade['timestamp']).isoformat()
    for point in legacy['equity_curve']:
        point['timestamp'] = pd.Timestamp(point['timestamp']).isoformat()
    differences = []
    for index in range(max(len(legacy['trades']),len(native['trades']))):
        left = legacy['trades'][index] if index < len(legacy['trades']) else None
        right = native['trades'][index] if index < len(native['trades']) else None
        differences.append({'index':index,'legacy':left,'nautilus':right,
            'same_time_side':left is not None and right is not None and left['timestamp']==right['timestamp'] and left['side']==right['side'],
            'delta_price':right['price']-left['price'] if left and right else None,
            'delta_quantity':right['quantity']-left['quantity'] if left and right else None,
            'delta_fee':right['fee']-left['fee'] if left and right else None})
    mark = float(frame.close.iloc[-1])
    def ledger(trades):
        notional = sum((1 if t['side']=='SELL' else -1)*t['quantity']*t['price'] for t in trades)
        position = sum((1 if t['side']=='BUY' else -1)*t['quantity'] for t in trades)*mark
        fees = sum(t['fee'] for t in trades)
        return notional, position, fees, capital+notional+position-fees
    old_ledger, new_ledger = ledger(legacy['trades']), ledger(native['trades'])
    attribution = {'execution_notional_delta':new_ledger[0]-old_ledger[0],
        'final_position_mark_delta':new_ledger[1]-old_ledger[1],
        'fee_contribution':old_ledger[2]-new_ledger[2],
        'native_money_rounding_residual':native['metrics']['final_equity']-new_ledger[3],
        'legacy_float_residual':-(legacy['metrics']['final_equity']-old_ledger[3])}
    attribution['explained_pnl_delta'] = sum(attribution.values())
    attribution['unexplained_residual'] = native['metrics']['pnl']-legacy['metrics']['pnl']-attribution['explained_pnl_delta']
    result = {'mode':'offline_backtest_only','nautilus_version':VERSION,
        'environment':{'python':platform.python_version(),'platform':platform.platform(),
                       'packages':{p:version(p) for p in ('nautilus_trader','pandas','numpy','pyarrow')}},
        'strategy':{'name':'moving_average','source_hash':spec['source_hash']},'config':settings,
        'dataset':{'rows':len(frame),'start':frame.timestamp.iloc[0].isoformat(),
                   'end':(frame.timestamp.iloc[-1]+STEP).isoformat(),'sha256':fingerprint(frame),'gaps':0},
        'legacy':legacy,'nautilus':native,'trade_comparison':differences,
        'pnl_attribution':attribution,
        'metric_deltas':{k:(native['metrics'][k]-v if native['metrics'][k] is not None and v is not None else None) for k,v in legacy['metrics'].items()},
        'timings':{'samples':timings,'median':{k:median(t[k] for t in timings if k in t) for k in timings[0]},
                   'report_export_once_s':native['timings'].get('native_reports_and_catalog_s')},
        'assumptions':['No network, no credentials, no live client.',
            'Closed Bars first, then synthetic next-open QuoteTicks at equal timestamps; stable engine ordering.',
            'Slippage encoded in synthetic bid/ask; unlimited L1 displayed size; no intrabar execution.',
            'Native EUR Money rounds cash and commissions to cents; legacy retains float precision.',
            'Synthetic price precision 8; Kraken price tick unavailable in local rules; not a verified live instrument.',
            'Common Sharpe uses every 5-minute equity return, warmup included, rf=0, ddof=1, 365-day annualization.',
            'Final position marked at close, never force-liquidated. Native return statistics use their own conventions.',
            'Current minimum/precision snapshot applied to entire history, not historically point-in-time.']}
    if output is not None:
        # La source exacte est figée pour rejouer l'expérience sans modifier le cache utilisateur.
        frame.to_parquet(output/'input.parquet',index=False)
        (output/'rules.json').write_text(json.dumps(clean(rules),indent=2))
        (output/'comparison.json').write_text(json.dumps(clean(result),indent=2,allow_nan=False))
    return clean(result)
