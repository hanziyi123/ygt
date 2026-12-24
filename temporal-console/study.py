"""Refit nested models on forward folds. Only x enters training. No truth or process list."""
from settings import *
from concurrent.futures import ProcessPoolExecutor
from scipy.signal import lfilter
from scipy.fft import rfft,irfft,next_fast_len
SEEDS=[11,29,47];WIDTH=(128,64)
def choose_lags(x,ix,L,Y,target_index=None):
 targets=range(x.shape[1]) if target_index is None else (target_index,)
 # Same opportunity for every minute. Use only pre-validation observations.
 if L<=9:return {(i,j):np.arange(1,L+1) for i in range(x.shape[1]) for j in targets}
 n=ix[-1]+1;size=next_fast_len(n*2);p=x.shape[1]
 y0=standard(Y,len(ix));e=np.zeros((n,len(targets)))
 for col,j in enumerate(targets):
  u=standard(x[ix[:,None]-np.arange(1,5),j],len(ix))
  e[ix,col]=y0[:,j]-u@np.linalg.lstsq(u,y0[:,j],rcond=None)[0]
 d={};v=rfft(e,size,axis=0)
 for i in range(p):
  a=x[:n,i];z=(a-np.nanmean(a))/max(1e-10,np.nanstd(a))
  features=np.stack([z,abs(z),np.diff(z,prepend=np.nan)],axis=1)
  features=np.nan_to_num((features-np.nanmean(features,axis=0))/np.nanstd(features,axis=0).clip(1e-9))
  peak=np.zeros((L,len(targets)))
  for col in features.T:
   peak=np.maximum(peak,abs(irfft(rfft(col,size).conj()[:,None]*v,size,axis=0)[1:L+1]))
  for col,j in enumerate(targets):
   a=peak[:,col].copy();sel=set()
   for _ in range(6):
    t=int(a.argmax());sel.add(t+1);a[max(0,t-2):t+3]=-1
   if i==j:sel|={1,2,3,4}
   d[i,j]=np.array(sorted(sel))
 return d
def plan(d,L,variant,target_index=None):
 x=d.to_numpy(float);ix=origins(x,L)
 if len(ix)<400:raise ValueError('insufficient continuous observations')
 # Fixed target transformation for each series under both layouts.
 initial=ix[:len(ix)//4];_,diff=target(x,initial,len(initial))
 y=x[ix].copy();y[:,diff]-=x[ix-1][:,diff]
 cuts=np.linspace(len(ix)//2,len(ix),6,dtype=int)
 for f,(v,z) in enumerate(zip(cuts,cuts[1:])):
  start=0 if variant=='expanding' else max(0,v-len(ix)//2)
  tr=v-(v-start)//5
  assert start<tr<v<z
  loc=choose_lags(x,ix[start:tr],L,y[start:tr],target_index)
  yield f,ix[start:z],tr-start,v-start,y[start:z],diff,loc
def panel_data(x,idx,tr,yy,loc,j):
 src,lag=map(np.array,zip(*[(i,int(t)) for i in range(x.shape[1]) for t in loc[i,j]]))
 X=standard(x[idx[:,None]-lag,src],tr);u=yy[:,j];sd=max(1e-9,u[:tr].std())
 return src,lag,X,(u-u[:tr].mean())/sd,sd
def run(job, dataset=None, output=None, *, target_index=None):
 from matched import panel
 name,variant=job;folder=output if output is not None else R/'loss'/variant/name;folder.mkdir(parents=True,exist_ok=True)
 if (folder/'done.json').exists():return
 d,L=dataset;x=d.to_numpy(float);p=x.shape[1];names=list(d)
 for f,idx,tr,va,y,diff,loc in plan(d,L,variant,target_index):
  out=folder/f'{f}.npz'
  if out.exists():continue
  order=[];losses=[];valid=[];lags=[]
  for j in (range(p) if target_index is None else (target_index,)):
   src,lag,X,u,sd=panel_data(x,idx,tr,y,loc,j)
   ids=[(i,) for i in range(p) if i!=j]
   # Highly correlated clusters are assessed jointly as a diagnostic only.
   c=np.corrcoef(x[idx[:tr]].T);seen={j}
   for i in range(p):
    if i in seen:continue
    group={i}
    while True:
     nxt={q for r in group for q in range(p) if q!=j and abs(c[r,q])>=.95}|group
     if nxt==group:break
     group=nxt
    seen|=group
    if len(group)>1:ids.append(tuple(sorted(group)))
   one=np.ones(len(src),bool);without=[~np.isin(src,t) for t in ids]
   ml=np.array([one]+[m if h==0 else one for m in without for h in (0,1)])
   mn=np.array([one]+[m for m in without for h in (0,1)])
   v,b=panel(X,u,src,ml,mn,tr,va,SEEDS,WIDTH)
   for a,t in enumerate(ids):
    off=[2*a+1,2*a+2,0]
    order.append(('|'.join(names[i] for i in t),names[j]));valid.append(v[off])
    losses.append(b[off].astype(float)*sd**2)
    lags.append(enc(lag[np.isin(src,t)]))
  np.savez_compressed(out,order=order,loss=losses,v=valid,lags=lags,ix=idx[va:],diff=diff,tr=tr,va=va)
  info(variant,f,len(idx)-va)
 dump(dict(names=names,L=L,variant=variant,diff=diff.tolist(),n=len(d),hash=hashlib.sha256(pd.util.hash_pandas_object(d,index=True).values.tobytes()).hexdigest()),folder/'done.json')
 info('trained',name,variant)
