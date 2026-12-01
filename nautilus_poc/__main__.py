"""POC comparatif BTC/EUR 5 min, entièrement hors ligne."""
import argparse
import json
from pathlib import Path
import sys

import pandas as pd
from .compare import clean, compare


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,default=Path('market_data/kraken/XBTEUR_5m.parquet'))
    parser.add_argument('--rules',type=Path,default=Path('market_data/kraken/XBTEUR_rules.json'))
    parser.add_argument('--start',required=True)
    parser.add_argument('--end',required=True)
    parser.add_argument('--output',type=Path,required=True,help='Nouveau dossier, ne doit pas exister')
    for key,default in [('capital',50.),('fee-rate',.0025),('slippage-rate',.001),('position-size',.1)]:
        parser.add_argument('--'+key,type=float,default=default)
    parser.add_argument('--short-window',type=int,default=10)
    parser.add_argument('--long-window',type=int,default=30)
    parser.add_argument('--repeats',type=int,default=3)
    args=parser.parse_args(argv)
    try:
        result=compare(pd.read_parquet(args.data),json.loads(args.rules.read_text()),start=args.start,end=args.end,
            output=args.output,capital=args.capital,fee_rate=args.fee_rate,slippage_rate=args.slippage_rate,
            position_size=args.position_size,short_window=args.short_window,long_window=args.long_window,repeats=args.repeats)
        print(json.dumps(clean({k:result[k] for k in ('mode','dataset','metric_deltas','timings')}),indent=2,allow_nan=False))
        return 0
    except Exception as error:
        print(json.dumps({'status':'error','type':type(error).__name__,
            'message':str(error) if isinstance(error,(ValueError,FileExistsError,FileNotFoundError)) else 'POC interrompu ; consulter les tests hors ligne.'},ensure_ascii=False),file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
