import numpy as np
import pandas as pd

from research.dqt.adaptive import (
    FEATURES, eligible_indices, fit, forward, hurdle, crossings, synchronize, evaluate,
)
from research.dqt.event_tape import NS


def test_same_receipt_time_does_not_read_other_stream_or_later_same_lane_event():
    book=pd.DataFrame({'t':[NS,2*NS,2*NS],'segment':[1]*3,'mid':[100.,101.,102.],'spread':[.001]*3})
    trades=pd.DataFrame({'t':[NS,2*NS]})
    data=synchronize(book,trades,np.arange(3.)[:,None],np.array([[10.],[20.]]))
    assert np.allclose(data['x'][:,0],[0.,np.nan,1.,2.,0.],equal_nan=True)
    assert np.allclose(data['x'][:,1],[np.nan,10.,10.,10.,20.],equal_nan=True)


def test_old_other_lane_features_expire():
    book=pd.DataFrame({'t':[0,120*NS],'segment':[1,1],'mid':[100.,101.],'spread':[.001,.001]})
    trades=pd.DataFrame({'t':[NS]})
    d=synchronize(book,trades,np.ones((2,1)),np.ones((1,1)))
    assert np.isnan(d['x'][-1,1]) # old trade feature must not be forward-filled
    assert np.isfinite(d['x'][-1,0])


def test_time_target_uses_only_quote_by_horizon_not_future_quote():
    book=pd.DataFrame({'t':[0,29*NS,31*NS,60*NS],'segment':[1]*4,'mid':[100.,101.,102.,110.],'spread':[.001]*4})
    mark={'t':np.array([0]),'bi':np.array([0]),'mid':np.array([100.]),'book_segment':np.array([1])}
    y,at=forward(mark,book,'s30',70*NS)
    assert at[0]==30*NS and np.isclose(y[0],1e4*np.log(101/100))


def test_disjoint_intervals_and_no_phantom_upward_crossing():
    t=np.arange(8,dtype=np.int64)
    assert eligible_indices(t,t+2,np.ones(8,dtype=bool)).tolist()==[0,3,6]
    passed=np.array([True,True,False,True,True,False,True,True])
    seg=np.array([1,1,1,1,1,1,2,2])
    assert np.flatnonzero(crossings(passed,seg,np.ones(8,dtype=bool))).tolist()==[3]
    assert not crossings(passed,seg,passed).any()


def test_training_only_fit_signs_and_regularization():
    rng=np.random.default_rng(42)
    x=rng.normal(size=(400,4))
    y=4-2*x[:,0]+.5*x[:,1]
    a,b=fit(x,y,'ols')
    assert np.isclose(a,4) and np.allclose(b,[-2,.5,0,0],atol=1e-10)
    r=fit(x,y,'ridge')[1]
    l=fit(x,y,'lasso')[1]
    assert -2<r[0]<0 and l[0]<0 and l[2]==0 and l[3]==0


def test_cost_hurdle_increases_with_spread_and_sol_impact():
    a=hurdle(np.array([0,.001]),'BTC/EUR')
    assert a[0]>180 and a[1]>a[0]
    assert hurdle(np.array([.001]),'SOL/EUR')[0]>a[1]


def test_walk_forward_excludes_labels_not_matured_at_holdout():
    from research.dqt.adaptive import HORIZONS
    t=np.arange(100,dtype=np.int64)*NS
    observations=np.ones((len(t),len(FEATURES)))
    arr=dict(t=t,x=observations,mid=np.ones(len(t)),book_segment=np.ones(len(t)),
             spread=np.zeros(len(t)),asset='BTC/EUR',start=0)
    train=dict(arr,day='2026-01-01',phase='training',
               labels={h:(np.ones(len(t)),t+1_000*NS) for h in HORIZONS})
    out=dict(arr,day='2026-01-02',phase='test',start=100*NS,
             labels={h:(np.ones(len(t)),t+NS) for h in HORIZONS})
    r=evaluate([train,out])
    assert len(r)==len(HORIZONS)
    assert all(x['train_n']==0 and x['status']=='insufficient_training' for x in r)
