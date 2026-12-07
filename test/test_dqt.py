import numpy as np
import pandas as pd

from research.dqt.study import (
    SEC, asset_day, bootstrap, estimate, phase, primary_test, scan,
)


def test_distribution_uses_only_returns_before_event():
    basis=np.arange(20.,dtype=float)**2
    z,sigma,_=estimate(basis,5)
    b=basis.copy()
    b[10]+=200
    changed,s2,_=estimate(b,5)
    assert np.isclose(sigma[10],np.std(basis[5:10],ddof=1))
    assert sigma[10]==s2[10]
    assert changed[10]>z[10]
    assert np.allclose(z[:10],changed[:10],equal_nan=True)
    assert s2[11]!=sigma[11]


def quote_fixture(seconds):
    base=pd.Timestamp("2026-12-01",tz="UTC").value//1000
    return pd.DataFrame(dict(timestamp=base+np.array(seconds)*SEC,
        local_timestamp=base+np.array(seconds)*SEC,
        bid_price=np.arange(len(seconds),dtype=float)+100,
        ask_price=np.arange(len(seconds),dtype=float)+101,
        bid_amount=2.,ask_amount=1.))


def test_quote_availability_and_gap_censoring():
    q=quote_fixture([0,5,10,60,61,500,501])
    q.loc[1,"local_timestamp"]+=2*SEC
    data,meta=asset_day(q,None,"2026-12-01")
    assert data["mid"][5]==100.5
    assert data["mid"][7]==101.5
    assert np.isclose(data["future"][1][0],1e4*np.log(103.5/100.5))
    assert np.isnan(data["mid"][100])
    assert meta["quote_gap_count_over_120s"]==1
    assert meta["trades"] is None


def test_a_large_quote_gap_invalidates_label_even_with_two_valid_prices():
    q=quote_fixture([0,1,299,300])
    data,_=asset_day(q,None,"2026-12-01")
    # The samples themselves exist, but no label may bridge this silence.
    assert data["mid"][0]==100.5
    assert data["mid"][300]==103.5
    assert np.isnan(data["future"][5][0])


def test_trades_received_after_decision_are_not_known_and_signed_eur():
    q=quote_fixture([0,5,10,60])
    base=q.timestamp.iloc[0]
    t=pd.DataFrame(dict(timestamp=[base+SEC,base+2*SEC],
                        local_timestamp=[base+SEC+1,base+2*SEC+1],
                        price=[100.,102.],amount=[.5,.5],id=[20,21],side=["buy","sell"]))
    d,_=asset_day(q,t,"2026-12-01")
    assert d["volume"][1]==0
    assert d["volume"][2]==50
    assert d["signed"][2]==50
    assert d["signed"][3]==-51


def test_empirical_unsupported_tails_not_silently_extrapolated():
    _,_,coarse=estimate(np.arange(20.),5,quantiles=True)
    assert not coarse
    _,_,fine=estimate(np.arange(2000.),1800,quantiles=True)
    assert len(fine)==4


def test_frozen_calendar_and_underpowered_gate():
    assert [phase(d) for d in ("2026-08-31","2026-09-01","2026-11-01","2026-12-01")]==["estimation","selection","validation","test"]
    assert not primary_test([])["pooled"]["qualified"]


def test_bootstrap_preserves_groups_and_seed():
    y=np.array([1.,0.,3.,5.,4.,8.,9.,10.])
    g=np.repeat(np.arange(4),2)
    a,n=bootstrap(y,g)
    assert n==4 and a[0]<y.mean()<a[1]
    assert bootstrap(y,g)==(a,n)
    assert bootstrap(y,np.zeros(8))==(None,1)
