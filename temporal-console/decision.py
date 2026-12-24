"""Paired held-out error comparison. No use of graph labels, chronology fixed by study.py."""
from settings import *
from scipy.stats import t
from collections import defaultdict
ALPHA=.05
def holm(p):
 p=np.asarray(p);idx=np.argsort(p);a=np.empty_like(p,dtype=float)
 a[idx]=np.minimum(1,np.maximum.accumulate(p[idx]*(len(p)-np.arange(len(p)))))
 return a
def stats(losses):
 # Compare each model to the very same deleted-source model.
 # Each out-of-time observation counts once. Blocks never cross folds or gaps.
 n=sum(len(i) for i,b in losses);block=max(4,int(np.ceil(n**(1/3))))
 q=np.concatenate([b for _,b in losses],axis=1);l0,l1,l2=q.mean(axis=1)
 mean=np.array([l0-l1,l0-l2]);batches=[]
 for ix,x in losses:
  a=x[0]-x[1:]
  for run in np.split(a,np.flatnonzero(np.diff(ix)!=1)+1,axis=1):
   for v in np.array_split(run,max(1,round(run.shape[1]/block)),axis=1):
    batches.append((v-mean[:,None]).sum(1))
 B=len(batches)
 se=np.sqrt(np.sum(np.square(batches),axis=0)*B/max(1,B-1))/n
 z=np.divide(mean,se,out=np.zeros(2),where=se>0)
 pv=t.sf(z,B-1) if B>=10 else np.ones(2)
 gain=100*mean/max(l0,1e-15)
 return dict(n=n,blocks=B,L0=l0,L1=l1,L2=l2,lin=gain[0],joint=gain[1],extra=100*(l1-l2)/max(l0,1e-15),p1=pv[0],p2=pv[1],t1=z[0],t2=z[1])
def assess(folder):
 rows=defaultdict(list);folds=defaultdict(list);meta=json.loads((folder/'done.json').read_text(encoding='utf8'))
 for f in range(5):
  with np.load(folder/f'{f}.npz') as b:
   ix,order,x,valid,lags=b['ix'],b['order'],b['loss'],b['v'],b['lags']
   assert np.array_equal(b['diff'],meta['diff']) and np.all(np.diff(ix)>0)
   for a,(source,target) in enumerate(order):
    key=(str(source),str(target));rows[key].append((ix,x[a]))
    L=x[a].mean(1);chosen=1 if valid[a,1]<=valid[a,2] else 2
    folds[key].append(dict(source=key[0],target=key[1],fold=f+1,selected_branch=chosen,selected_gain=100*(L[0]/max(L[chosen],1e-15)-1),L0=L[0],L1=L[1],L2=L[2],n=len(ix),lag_inputs=lags[a]))
 records=[]
 for key,obs in rows.items():
  assert all(a[-1]<b[0] for (a,_),(b,_) in zip(obs,obs[1:]))
  v=stats(obs);ft=folds[key];v.update(source=key[0],target=key[1],is_group='|' in key[0],folds=len(obs),median=np.median([r['selected_gain'] for r in ft]),lin_hits=sum(r['L1']<r['L0'] for r in ft),joint_hits=sum(r['L2']<r['L0'] for r in ft))
  records.append(v)
 a=pd.DataFrame(records)
 for _,w in a.groupby('target'):
  q=holm(w[['p1','p2']].to_numpy().ravel()).reshape(-1,2)
  a.loc[w.index,'adj1']=q[:,0];a.loc[w.index,'adj2']=q[:,1]
 a['or_score']=a[['lin','extra']].max(axis=1)
 a['common_score']=a[['lin','joint']].max(axis=1)
 a['evidence']=a[['t1','t2']].max(axis=1)
 a['raw_or']=a.or_score>0
 a['candidate']=a.common_score>0
 a['oldvote']=a['median']>0
 a['confirmed']=a.candidate&((a.adj1<=ALPHA)|(a.adj2<=ALPHA))&(a.folds==5)
 a['branch']=np.select([(a.adj1<=ALPHA)&(a.adj2<=ALPHA),a.adj1<=ALPHA,a.adj2<=ALPHA],['两种均有证据','线性可用','仅联合模型通过'],default='未通过')
 a['status']=np.select([a.confirmed,a.candidate],['通过','候选'],'未见正增益')
 a['weight']=0.
 # Conservative gain used for relative importance, one weight per source. Never sum lin + joint.
 use=a.confirmed&~a.is_group
 w=np.maximum(np.where(a.adj1<=ALPHA,a.lin,0),np.where(a.adj2<=ALPHA,a.joint,0))
 a.loc[use,'weight']=100*w[use]/pd.Series(w[use],index=a.index[use]).groupby(a.loc[use,'target']).transform('sum')
 assert (a.confirmed<=a.candidate).all() and np.allclose(a.joint,a.lin+a.extra)
 return a,pd.DataFrame([u for v in folds.values() for u in v])
