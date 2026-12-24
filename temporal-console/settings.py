from pathlib import Path
import sys,os,json,time,hashlib
for k in ['OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS','NUMEXPR_NUM_THREADS']:os.environ[k]='1'
import pandas as pd,numpy as np
R=Path(__file__).resolve().parent
def save(df,path):
    path.parent.mkdir(exist_ok=True,parents=True)
    df.to_csv(path,index=False,encoding='utf-8-sig',float_format='%.13g')
def dump(obj,path):path.write_text(json.dumps(obj,ensure_ascii=False,indent=2,default=lambda v:v.item()),encoding='utf8')
def info(*args):print(time.strftime('%H:%M:%S'),*args,flush=True)
def desc(ids,step=1):
    runs=[]
    for k in sorted(set(ids)):
        if runs and runs[-1][-1]+step==k:runs[-1].append(k)
        else:runs.append([k])
    return ' / '.join(str(a[0])+(f'–{a[-1]}' if len(a)>1 else '') for a in runs)
def parse(s):
    return set(int(float(u)) for u in str(s).split('|') if u and u!='nan')
def enc(x):return '|'.join(map(str,sorted(set(x))))
def origins(x,L):return np.flatnonzero(pd.Series(np.isfinite(x).all(1)).rolling(L+1).sum().to_numpy()==L+1)
def standard(z,tr):
    return (z-z[:tr].mean(0))/z[:tr].std(0).clip(1e-8)
def target(x,idx,tr):
    y=x[idx];dy=y-x[idx-1]
    diff=dy[:tr].std(0)<.55*y[:tr].std(0)
    return np.where(diff,dy,y),diff
def blocked(names,rules):
    return {(names.index(a['source']),names.index(a['target'])) for a in rules}

