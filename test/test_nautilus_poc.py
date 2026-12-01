"""Tests natifs optionnels : installer requirements-nautilus.txt pour les exécuter."""
import json
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest

pytest.importorskip('nautilus_trader', reason='POC optionnel : requirements-nautilus.txt requis')
from nautilus_poc.compare import compare
from nautilus_poc.data import fingerprint, instrument_for, native_data, select_data

RULES={'symbol':'XBTEUR','ordermin':'0.00006','costmin':'.45','lot_decimals':8}


def history(rising=False):
    prices=np.arange(100,200,dtype=float) if rising else np.r_[np.arange(100,150),np.arange(150,100,-1)].astype(float)
    return pd.DataFrame({'timestamp':pd.date_range('2026-01-01',periods=100,freq='5min',tz='UTC'),
        'open':prices,'high':prices+1,'low':prices-1,'close':prices,'volume':np.ones(100)})


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr('requests.sessions.Session.request',Mock(side_effect=AssertionError('Réseau interdit')))
    monkeypatch.setenv('KRAKEN_API_KEY','must-not-use')
    monkeypatch.setenv('KRAKEN_LIVE_API_KEY','must-not-use')


def run(frame=None, **kwargs):
    return compare(history() if frame is None else frame,kwargs.pop('rules',RULES),repeats=1,**kwargs)


def test_native_fills_and_next_open_match_legacy():
    result=run()
    assert len(result['trade_comparison']) == 2
    assert all(t['same_time_side'] for t in result['trade_comparison'])
    assert result['nautilus']['trades'][0]['timestamp'] == history().timestamp.iloc[30].isoformat()
    assert result['nautilus']['trades'][0]['price'] == pytest.approx(130*1.001)
    assert [p['timestamp'] for p in result['legacy']['equity_curve']] == [p['timestamp'] for p in result['nautilus']['equity_curve']]
    assert result['nautilus']['metrics']['trade_count'] == 2
    assert abs(result['pnl_attribution']['unexplained_residual']) < 1e-10


def test_zero_fee_and_slippage_parity():
    result=run(fee_rate=0,slippage_rate=0)
    assert result['metric_deltas']['pnl'] == pytest.approx(0,abs=.02)
    assert result['nautilus']['metrics']['fees'] == 0
    assert all(t['delta_price'] == 0 for t in result['trade_comparison'])


def test_native_fee_rounding_is_measured_not_hidden():
    result=run()
    assert result['legacy']['metrics']['fees'] != result['nautilus']['metrics']['fees']
    assert result['nautilus']['metrics']['fees'] == pytest.approx(.02)
    assert result['pnl_attribution']['explained_pnl_delta'] == pytest.approx(result['metric_deltas']['pnl'],abs=1e-10)


@pytest.mark.parametrize('rules',[{**RULES,'ordermin':'1'},{**RULES,'costmin':'100'}])
def test_minimum_quantity_or_cost_prevents_transactions(rules):
    result=run(rules=rules)
    assert not result['nautilus']['trades'] and not result['legacy']['trades']
    assert result['nautilus']['rejections'] and result['legacy']['rejections']


def test_native_risk_remains_enabled(monkeypatch):
    # Même sans la garde précise du POC, le RiskEngine natif bloque le minimum.
    monkeypatch.setattr('nautilus_poc.strategy.order_rejection',lambda *args:None)
    result=run(rules={**RULES,'ordermin':'1'})
    assert not result['nautilus']['trades']
    assert result['nautilus']['rejections']
    assert any('minimum' in r['reason'].lower() for r in result['nautilus']['rejections'])


def test_last_position_is_not_force_closed():
    result=run(history(rising=True))
    assert [t['side'] for t in result['nautilus']['trades']] == ['BUY']
    assert result['nautilus']['metrics']['closed_trades'] == 0
    assert result['nautilus']['metrics']['final_equity'] > 50
    assert abs(result['pnl_attribution']['unexplained_residual']) < 1e-10


def test_flat_data_no_trades_and_undefined_sharpe():
    frame=history()
    for key in ('open','high','low','close'):
        frame[key]=100.
    result=run(frame)
    assert result['nautilus']['metrics']['trade_count'] == 0
    assert result['nautilus']['metrics']['sharpe_ratio'] is None
    assert result['legacy']['metrics']['pnl'] == result['nautilus']['metrics']['pnl'] == 0


def test_conversion_closed_timestamps_and_final_mark():
    frame=select_data(history())
    inst=instrument_for(RULES,.0025)
    bar_type,bars,quotes=native_data(frame,inst,.001)
    assert len(bars)==100 and len(quotes)==101
    assert bars[0].ts_event == int(frame.timestamp.iloc[1].value)
    assert bars[0].ts_init == bars[0].ts_event == quotes[1].ts_init
    assert quotes[-1].ts_event > quotes[-2].ts_event
    assert inst.min_quantity.as_double() == .00006
    assert inst.min_notional.as_double() == .45
    assert str(inst.id) == 'BTC/EUR.KRAKEN'


@pytest.mark.parametrize('damage',['gap','duplicate','off_grid','nan','bad_ohlc','empty'])
def test_invalid_history_fails(damage):
    frame=history()
    if damage=='gap':frame=frame.drop(50)
    if damage=='duplicate':frame.loc[50,'timestamp']=frame.timestamp.iloc[49]
    if damage=='off_grid':frame['timestamp']+=pd.Timedelta(seconds=1)
    if damage=='nan':frame.loc[50,'close']=np.nan
    if damage=='bad_ohlc':frame.loc[50,'high']=1
    if damage=='empty':frame=frame.iloc[:0]
    with pytest.raises(ValueError):
        run(frame)


@pytest.mark.parametrize('kwargs',[{'capital':float('nan')},{'capital':0},{'capital':50.001},
    {'position_size':2},{'fee_rate':1},{'slippage_rate':-1},{'short_window':30},
    {'long_window':1},{'repeats':0}])
def test_invalid_settings_fail(kwargs):
    kwargs.setdefault('repeats',1)
    with pytest.raises(ValueError):
        compare(history(),RULES,**kwargs)


def test_input_unchanged_native_reports_and_catalog(tmp_path):
    from nautilus_trader.persistence.catalog import ParquetDataCatalog
    frame=history()
    original=frame.copy(deep=True)
    output=tmp_path/'experiment'
    result=run(frame,output=output)
    pd.testing.assert_frame_equal(frame,original)
    assert result['dataset']['sha256'] == fingerprint(select_data(frame))
    for name in ('orders','fills','order_fills','positions','account'):
        assert (output/f'nautilus_{name}.csv').is_file()
    catalog=ParquetDataCatalog(str(output/'catalog'))
    assert len(catalog.bars()) == 100
    assert len(catalog.quote_ticks()) == 101
    assert json.loads((output/'comparison.json').read_text())['mode']=='offline_backtest_only'
    before=(output/'comparison.json').read_bytes()
    with pytest.raises(FileExistsError):
        run(frame,output=output)
    assert before==(output/'comparison.json').read_bytes()


def test_parameters_and_period_are_explicit():
    result=run(short_window=3,long_window=6,start='2026-01-01T01:00Z',end='2026-01-01T07:00Z')
    assert result['config']['short_window']==3 and result['config']['long_window']==6
    assert result['dataset']['start']=='2026-01-01T01:00:00+00:00'
    assert result['dataset']['end']=='2026-01-01T07:00:00+00:00'
    assert all(t['same_time_side'] for t in result['trade_comparison'])


def test_common_sharpe_includes_warmup():
    result=run()
    curve=result['nautilus']['equity_curve']
    equity=np.array([p['equity'] for p in curve])
    returns=np.diff(equity)/equity[:-1]
    assert len(returns)==99
    assert np.all(returns[:29]==0)
    expected=returns.mean()/returns.std(ddof=1)*np.sqrt(365*24*12)
    assert result['nautilus']['metrics']['sharpe_ratio']==pytest.approx(expected)
    after_warmup=returns[29:]
    assert expected!=pytest.approx(after_warmup.mean()/after_warmup.std(ddof=1)*np.sqrt(365*24*12))


def test_exact_notional_guard_precedes_native_cent_rounding():
    # 10 % de 4,50 EUR, puis arrondi de quantité : notional juste sous 0,45.
    result=run(capital=4.5,fee_rate=0,slippage_rate=0)
    first_open=history().timestamp.iloc[30].isoformat()
    assert result['nautilus']['rejections'][0]['timestamp']==first_open
    assert all(t['timestamp']!=first_open for t in result['nautilus']['trades'])
    assert all(t['timestamp']!=first_open for t in result['legacy']['trades'])


def test_wrong_native_version_is_refused(monkeypatch):
    monkeypatch.setattr('nautilus_poc.compare.version',lambda _: '2.0.0')
    with pytest.raises(ValueError,match='1.231.0'):
        run()


def test_cli_runs_offline_and_reports_invalid_data(tmp_path,capsys):
    from nautilus_poc.__main__ import main
    data,rules=tmp_path/'input.parquet',tmp_path/'rules.json'
    frame=history()
    frame.to_parquet(data,index=False)
    rules.write_text(json.dumps(RULES))
    args=['--data',str(data),'--rules',str(rules),'--start','2026-01-01',
          '--end','2026-01-02','--output',str(tmp_path/'result'),'--repeats','1']
    assert main(args)==0
    assert json.loads(capsys.readouterr().out)['mode']=='offline_backtest_only'
    frame['timestamp']+=pd.Timedelta(seconds=1)
    frame.to_parquet(data,index=False)
    assert main(args)==1
    failure=json.loads(capsys.readouterr().err)
    assert failure['type']=='ValueError'
    assert 'must-not-use' not in json.dumps(failure)
