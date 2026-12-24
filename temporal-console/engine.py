from settings import *
from study import plan,panel_data,SEEDS,WIDTH

from units import enhance,fit_units,features
from concurrent.futures import ProcessPoolExecutor
from trace_net import panel

def localize(X,y,src,lag,tr,va,j):
 # Diagnostic only. Refit after deleting one time position and all its dependent units.
 d=X.shape[1];a=X[:tr];r=y[:tr]-a@np.linalg.solve(a.T@a/tr+.003*np.eye(d),a.T@y[:tr]/tr)
 units=fit_units(a,[r],src,[np.ones(d,bool)])[0]
 Z=X if not units else np.column_stack((X,features(X,tr,units)))
 g=Z[:tr].T@Z[:tr]/tr+.003*np.eye(Z.shape[1]);inv=np.linalg.inv(g)
 w=inv@(Z[:tr].T@y[:tr]/tr);err=Z[va:]@w-y[va:]
 shift=np.zeros((len(w),d))
 for k in range(d):
  if src[k]==j:continue
  ids=[k]+[d+i for i,(_,l,m) in enumerate(units) if k in (l,m)]
  shift[:,k]=inv[:,ids]@np.linalg.solve(inv[np.ix_(ids,ids)],w[ids])
 delta=Z[va:]@shift;gain=delta*(delta-2*err[:,None])
 return [(int(i),int(l),float(gain[:,k].mean()),len(err)) for k,(i,l) in enumerate(zip(src,lag)) if i!=j]
def task(args,dataset=None,base=None,work=None,*,target_index=None):
 name,f=args;out=work if work is not None else R/'run'/name;out.mkdir(exist_ok=True,parents=True)
 path=out/f'{f}.npz'
 if path.exists():return
 data,L=dataset;dd=data.to_numpy(float);names=list(data);p=len(names)
 path0=base if base is not None else BASE/'loss/expanding'/name
 assert hashlib.sha256(pd.util.hash_pandas_object(data,index=True).values.tobytes()).hexdigest()==json.loads((path0/'done.json').read_text())['hash']
 _,idx,tr,va,y,diff,loc=next(z for z in plan(data,L,'expanding',target_index) if z[0]==f)
 with np.load(path0/f'{f}.npz') as z:
  order,loss,ix=z['order'],z['loss'],z['ix']
 assert np.array_equal(ix,idx[va:])
 lags=[];mods=[];updated=loss.copy();drift=[]
 for j in (range(p) if target_index is None else (target_index,)):
  src,lag,X,u,sd=panel_data(dd,idx,tr,y,loc,j)
  lags.extend([(names[i],names[j],f,l,g,n) for i,l,g,n in localize(X,u,src,lag,tr,va,j)])
  rows=np.flatnonzero(order[:,1]==names[j]);one=np.ones(len(src),bool)
  without=[~np.isin(src,[names.index(i) for i in order[pos,0].split('|')]) for pos in rows]
  ml=np.array([one]+[m if h==0 else one for m in without for h in (0,1)])
  mn=np.array([one]+[m for m in without for h in (0,1)])
  pred=panel(X,u,src,ml,mn,tr,va,SEEDS,WIDTH)
  slots=[0]+[2*i+1 for i in range(len(rows))]
  raw=pred[:,slots,:].astype(float)
  baseline=((raw[:,:,va:]-u[va:])**2).mean(0)*sd**2
  err,mode=enhance(X,u,src,ml[slots],tr,va,raw)
  for a,pos in enumerate(rows):
   for q,b in [(a+1,0),(0,2)]:
    drift.append(abs(baseline[q].mean()/loss[pos,b].mean()-1))
    if mode[q]:updated[pos,b]=err[q]*sd**2
   mods.append([order[pos,0],names[j],f,len(mode[a+1]),len(mode[0])])
 assert np.array_equal(loss[:,1],updated[:,1])
 assert max(drift)<.001,(name,f,max(drift))
 save(pd.DataFrame(lags,columns=['source','target','fold','lag','gain','n']),out/f't{f}.csv')
 save(pd.DataFrame(mods,columns=['source','target','fold','deleted','full']),out/f'u{f}.csv')
 np.savez_compressed(path,ix=ix,order=order,loss=updated[:,[0,2]],drift=max(drift))
 info(name,f,max(drift))
