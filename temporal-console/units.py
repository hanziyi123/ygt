"""Fit a small nonlinear residual head. Hidden units use allowed inputs only."""
from settings import *
def basis(x):
 z=np.tanh(x)
 return z,np.hstack((np.abs(x),z,z*z))
def fit_units(x,residual,src,allowed):
 # x and residual are strictly fit-only. BIC-style screening on standardized correlations.
 n,d=x.shape;z,A=basis(x)
 A-=A.mean(0);A/=A.std(0).clip(1e-8)
 z=z-z.mean(0)
 pairs=np.triu_indices(d,1)
 size=3*d+len(pairs[0])
 norm=(z*z).T@(z*z)/n-(z.T@z/n)**2
 den=np.sqrt(norm.clip(1e-12))
 rows=[]
 for v,mask in zip(residual,allowed):
  v=(v-v.mean())/max(1e-9,v.std())
  a=A.T@v/np.sqrt(n);b=((z.T@(v[:,None]*z))/den/np.sqrt(n))[pairs]
  a[~np.tile(mask,3)]=0;b[~(mask[pairs[0]]&mask[pairs[1]])]=0
  score=abs(np.r_[a,b]);sel=np.flatnonzero(score>np.sqrt(2*np.log(size*n)))
  ids=[]
  for i in sel[np.argsort(-score[sel])[:int(np.log2(n))]]:
   if i<3*d:ids.append((int(i//d),int(i%d),int(i%d)))
   else:ids.append((3,int(pairs[0][i-3*d]),int(pairs[1][i-3*d])))
  rows.append(ids)
 return rows
def features(x,tr,ids):
 z=np.tanh(x);u=z-z[:tr].mean(0)
 a=np.column_stack([abs(x[:,i]) if r==0 else z[:,i] if r==1 else z[:,i]**2 if r==2 else u[:,i]*u[:,j] for r,i,j in ids])
 return standard(a,tr)
def enhance(x,y,src,ml,tr,va,pred):
 # pred: seeds x masks x time, including fit & inner validation.
 res=y[:tr]-pred[:,:,:tr].mean(0)
 units=fit_units(x[:tr],res,src,ml)
 mode=[]
 for k,ids in enumerate(units):
  if not ids:mode.append([]);continue
  Z=features(x,tr,ids)
  w=np.linalg.solve(Z[:tr].T@Z[:tr]/tr+.003*np.eye(len(ids)),Z[:tr].T@res[k]/tr)
  delta=Z@w
  e=pred[:,k,tr:va]-y[tr:va]
  if np.mean((e+delta[tr:va])**2)<np.mean(e**2):
   pred[:,k]+=delta;mode.append(ids)
  else:mode.append([])
 return ((pred[:,:,va:]-y[va:])**2).mean(0),mode

