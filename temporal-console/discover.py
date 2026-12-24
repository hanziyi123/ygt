"""Use only the discovery period. Pass future/test data separately to the forecasting application."""
from pathlib import Path
import argparse
from settings import *
from study import run
from engine import task
from network import build,masks
def discover(data,maxlag,out,*,graph_target=None):
 out=Path(out)
 if len(data.columns)<2 or not data.columns.is_unique:raise ValueError('At least two uniquely named measurement columns required')
 if any(not isinstance(c,str) or not c or '|' in c for c in data.columns):raise ValueError('Invalid column name')
 if maxlag<1 or not np.isfinite(data.dropna().to_numpy()).all() or (data.std()<=0).any():raise ValueError('Invalid lag or input series')
 if not isinstance(data.index,pd.DatetimeIndex) or data.index.has_duplicates or not data.index.is_monotonic_increasing or len(data.index)<2 or len(np.unique(np.diff(data.index)))!=1:raise ValueError('Supply regular time index with explicit NaN for gaps')
 if graph_target is not None and graph_target not in data.columns:raise ValueError('Unknown graph target')
 target_index=None if graph_target is None else list(data).index(graph_target)
 out.mkdir(parents=True,exist_ok=False)
 pair=(data,maxlag)
 run(('project','expanding'),pair,out/'base',target_index=target_index)
 for f in range(5):task(('project',f),pair,out/'base',out,target_index=target_index)
 g=build(out/'base',out)
 meta=dict(interval=str(data.index[1]-data.index[0]),lag_unit='sample steps',maxlag=maxlag,first=str(data.index[0]),last=str(data.index[-1]),nodes=list(data))
 if graph_target is not None:meta['target']=graph_target
 dump(meta,out/'metadata.json')
 return g
def main():
 p=argparse.ArgumentParser()
 for a in ('file','out','interval','until'):p.add_argument('--'+a,required=True)
 p.add_argument('--time');p.add_argument('--columns',nargs='+');p.add_argument('--maxlag',required=True,type=int)
 p.add_argument('--target');p.add_argument('--history',type=int);p.add_argument('--horizons',nargs='+',type=int)
 a=p.parse_args()
 d=pd.read_parquet(a.file) if a.file.lower().endswith('.parquet') else pd.read_csv(a.file)
 if a.time:d=d.set_index(a.time)
 if not isinstance(d.index,pd.DatetimeIndex) and d.index.dtype.kind in 'iuf':p.error('Specify --time with a timestamp column')
 d.index=pd.to_datetime(d.index,errors='raise')
 d=d.sort_index().loc[:a.until]
 if a.columns:d=d[a.columns]
 if not d.index.is_unique:p.error('Duplicate times')
 reg=d.asfreq(a.interval)
 if not d.index.isin(reg.index).all():p.error('Time is off grid, no samples dropped')
 if a.horizons and (a.target not in d.columns or not a.history or a.history<1 or min(a.horizons)<1):p.error('Provide target, positive history and horizons')
 g=discover(reg.astype(float),a.maxlag,a.out)
 for h in a.horizons or []:
  m,r=masks(g,a.target,h,a.history)
  np.savez(Path(a.out)/f'masks{h}.npz',**m);save(r,Path(a.out)/f'paths{h}.csv')
if __name__=='__main__':main()

