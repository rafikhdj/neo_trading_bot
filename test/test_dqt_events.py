import numpy as np
import pandas as pd

from research.dqt.event_study import analyse_feature, entries, labels, scores, thin
from research.dqt.event_tape import NS, asof_book, book_tape, trade_tape


def test_dynamic_statistics_exclude_current_and_future():
    a=np.r_[np.arange(20.),25.,12.,30.]
    x=scores(a,20)
    a[20:]=np.array([44.,11.,50.])
    y=scores(a,20)
    assert x['mean'][20]==y['mean'][20]==9.5
    assert np.isclose(x['sd'][20],np.std(np.arange(20.),ddof=1))
    assert y['z'][20]>x['z'][20]
    assert x['q'][.022750131948179195][0][20]==y['q'][.022750131948179195][0][20]
    assert np.isnan(x['z'][19])


def test_repeated_values_midrank_and_zero_sigma():
    s=scores(np.r_[np.ones(20),1.,2.,0.],20)
    assert s['sd'][20]==0 and np.isnan(s['z'][20])
    assert s['midrank'][20]==.5
    assert s['midrank'][21]==1.
    assert s['midrank'][22]==0.


def test_asof_trade_cannot_use_book_at_same_received_timestamp():
    book=pd.DataFrame({'t':[NS,2*NS,5*NS],'segment':[1,1,2],'mid':[100.,200.,300.]})
    ts=[NS,2*NS,5*NS,6*NS,8*NS]
    prices,s=asof_book(book,ts,strict=True)
    assert np.allclose(prices,[np.nan,100.,np.nan,300.,np.nan],equal_nan=True)
    assert s.tolist()==[-1,1,-1,2,-1]


def test_book_gap_waits_for_next_snapshot(tmp_path):
    p=tmp_path/'book.parquet';d=[]
    def add(t,kind,side,price,qty):
        d.append((t,t//10**6,kind,'BTC/EUR',side,str(price),str(qty)))
    def snap(t):
        for i in range(1000):
            add(t,'snapshot','bid',10000-i,1)
            add(t,'snapshot','ask',10001+i,1)
    snap(0)
    add(NS,'update','bid',10000,2)
    add(5*NS,'update','ask',10001,2)
    snap(6*NS)
    add(7*NS,'update','ask',10001,2)
    pd.DataFrame(d,columns=['received_time','transaction_time','event_type','symbol','side','price','quantity']).to_parquet(p)
    b,m=book_tape([p],'BTC/EUR',0,8*NS)
    assert b.t.tolist()==[NS,7*NS] and b.segment.tolist()==[1,2]
    assert m['unseeded_updates_in_window']==1
    assert np.isclose(b.obi5.iloc[0],1/11)


def test_l2_partial_snapshot_never_seeds(tmp_path):
    p=tmp_path/'book.parquet'
    cols=['received_time','transaction_time','event_type','symbol','side','price','quantity']
    pd.DataFrame([(0,0,'snapshot','SOL/EUR','ask','10','1'),
                  (0,0,'snapshot','SOL/EUR','bid','9','1'),
                  (NS,1000,'update','SOL/EUR','ask','10','2')],columns=cols).to_parquet(p)
    b,m=book_tape([p],'SOL/EUR',0,2*NS)
    assert b.empty and m['incomplete_snapshots']==1


def test_trade_id_gap_resets_flow_and_interval(tmp_path):
    p=tmp_path/'trades.parquet'
    n=42
    ids=[*range(20),*range(21,43)]
    pd.DataFrame(dict(received_time=np.arange(n)*NS,trade_id=ids,symbol='BTC/EUR',price='100',
                      quantity='0.5',is_buyer_maker=False)).to_parquet(p)
    book=pd.DataFrame({'t':np.arange(n)*NS,'segment':1,'mid':100.})
    a,m=trade_tape([p],'BTC/EUR',0,n*NS,book)
    assert a.tfi20.iloc[19]==1. and np.isnan(a.tfi20.iloc[20])
    assert np.isnan(a.intertrade_s.iloc[20]) and a.intertrade_s.iloc[21]==1.
    assert m['id_discontinuities']==1 and a.volume_eur.iloc[0]==50.


def test_tick_and_wallclock_labels_use_observed_updates_only():
    b=pd.DataFrame({'t':np.array([0,2,3,5,6])*NS,'segment':[1,1,1,2,2],'mid':[99.,100.,110.,120.,150.]})
    out=labels(b,b,is_book=True,end=7*NS)
    assert np.isclose(out['e1'][0][1],1e4*np.log(110/100))
    assert np.isnan(out['e1'][0][2])
    assert out['s1'][0][0]==0. # at t=1 only the t=0 book is known
    assert np.isclose(out['s1'][0][1],out['e1'][0][1])
    assert np.isnan(out['s1'][0][-1]) # exactly on terminal boundary


def test_crossings_and_non_overlap():
    mask=np.array([True,True,False,True,True,True])
    assert entries(mask).tolist()==[True,False,False,True,False,False]
    t=np.arange(len(mask))*NS
    assert thin(mask,t,t+2*NS).tolist()==[0,3]


def test_known_book_invalidation_blocks_carry_forward_before_stale_limit():
    book=pd.DataFrame({'t':[NS,2*NS,5*NS],'segment':[1,1,2],'mid':[100.,200.,300.]})
    book.attrs['invalid_at']=[2*NS+1]
    mid,seg=asof_book(book,[2*NS+2,5*NS+2],strict=True)
    assert np.isnan(mid[0]) and seg[0]==-1
    assert mid[1]==300 and seg[1]==2
