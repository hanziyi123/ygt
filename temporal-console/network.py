"""Graph construction only. No target IDs, engineering labels or simulation truth."""
from decision import assess,stats,holm,defaultdict,ALPHA
from settings import *
def build(base,work):
 old,_=assess(base)
 raw=defaultdict(list);lag=[]
 for f in range(5):
  with np.load(work/f'{f}.npz') as z:
   ix=z['ix']
   for key,err in zip(z['order'],z['loss']):
    raw[tuple(key)].append((ix,err[[0,0,1]]))
  lag.append(pd.read_csv(work/f't{f}.csv',dtype={'source':str,'target':str},keep_default_na=False))
 df=pd.DataFrame([dict(source=s,target=t,**stats(obs)) for (s,t),obs in raw.items()])
 assert list(zip(df.source,df.target))==list(zip(old.source,old.target))
 # Lock all original linear decisions, including their original family correction.
 for _,a in df.groupby('target'):
  df.loc[a.index,'adj2']=holm(np.column_stack([old.loc[a.index,'p1'],a.p2]).ravel()).reshape(-1,2)[:,1]
 df['lin']=old.lin;df['adj1']=old.adj1;df['t1']=old.t1
 df['linear']=(df.lin>0)&(df.adj1<=ALPHA)
 df['joint_ok']=(df.joint>0)&(df.adj2<=ALPHA)
 df['gain']=np.maximum(df.lin.where(df.linear,0),df.joint.where(df.joint_ok,0))
 df['confirmed']=df.gain>0;df['candidate']=df[['lin','joint']].max(axis=1)>0
 df['score']=df[['t1','t2']].max(axis=1)
 assert np.array_equal(df.linear,(old.lin>0)&(old.adj1<=ALPHA))
 df=df[~old.is_group].copy()
 df['weight']=100*df.gain/df.groupby('target').gain.transform('sum').replace(0,1)
 # Keep only the quantities that have a common definition across matched pairs.
 df=df[['source','target','lin','adj1','linear','joint','adj2','joint_ok','gain','score','confirmed','candidate','weight']]
 lag=pd.concat(lag);supports={}
 for (s,t,l),q in lag.groupby(['source','target','lag']):
  hits=sorted(q.fold[q.gain>0]+1)
  # A single step must exceed its across-window standard error. This is a stability heuristic, not a p-value.
  if len(hits)>=3 and np.average(q.gain,weights=q.n)>q.gain.sem():
   supports.setdefault((s,t),{})[int(l)]=[int(f) for f in hits]
 rec=[]
 for a in df.to_dict('records'):
  support=supports.get((a['source'],a['target']),{}) if a['confirmed'] else {}
  a.update(support=support,lag_minutes=sorted(support),lag_label=desc(support) or '未定位',status='通过' if a['confirmed'] else '候选' if a['candidate'] else '未入图',branch='两者均通过' if a['linear'] and a['joint_ok'] else '线性通过' if a['linear'] else '联合通过' if a['joint_ok'] else '未通过')
  rec.append(a)
 g=dict(nodes=json.loads((base/'done.json').read_text('utf8'))['names'],records=rec)
 dump(g,work/'graph.json')
 save(pd.DataFrame(rec).drop(columns='support'),work/'edges.csv')
 return g
def masks(g,target,h,history):
 names=g['nodes'];incoming={s:[] for s in names}
 for e in g['records']:
  if e['weight']>0:incoming[e['target']].append(e)
 M={k:np.zeros((history+1,len(names))) for k in ('G0','G1','G2','G3')}
 for a in M.values():a[:,names.index(target)]=1
 M['G1'][:]=1;avail={}
 for e in incoming[target]:
  j=names.index(e['source']);M['G2'][:,j]=1
  for tau in e['lag_minutes']:
   if h<=tau<=h+history:M['G3'][history+h-tau,j]=1;avail[j]=e['weight']
 M['G4']=M['G3'].copy()
 for j,w in avail.items():M['G4'][:,j]*=np.sqrt(len(avail)*w/sum(avail.values()))
 M['G5']=M['G4'].copy()
 # Breadth first. A later, longer path with the same visited subset and weaker support is dominated.
 from collections import deque
 todo=deque([((target,),(),frozenset(range(1,6)))])
 seen={};best={}
 while todo:
  path,ls,folds=todo.popleft()
  for e in incoming[path[0]]:
   x=e['source'];j=names.index(x)
   if x in path:continue
   for lag in e['lag_minutes']:
    tau=sum(ls)+lag
    ov=folds.intersection(e['support'].get(str(lag),e['support'].get(lag,[])))
    if tau>h+history or not ov:continue
    pp=(x,)+path;ll=(lag,)+ls
    if ls and tau>=h and j not in avail:
     rank=(-len(ov),len(ll),tau,pp,ll)
     if j not in best or rank<best[j][0]:best[j]=(rank,sorted(ov))
    # Stop once every shorter alternative from this state was already explored.
    key=(j,tau);states=seen.setdefault(key,[])
    if any(a.issubset(pp) and b>=ov for a,b in states):continue
    states.append((frozenset(pp),ov));todo.append((pp,ll,ov))
 rows=[]
 for j,((_,_,tau,path,ls),ov) in best.items():
  M['G5'][history+h-tau,j]=1
  rows.append([names[j],tau,tau-h,' → '.join(path),str(ls),str(ov)])
 return M,pd.DataFrame(rows,columns=['来源','累计步数','回看步数','路径','逐段滞后','共同支持窗口'])
