"""Masked linear + learned ReLU MLP. Same starting weights and minibatch draws across contrasts."""
from settings import *
import torch,math
torch.set_num_threads(1)
def panel(x,y,src,ml,mn,mid,va,seeds,width):
    src=np.asarray(src);d=x.shape[1];a,b=width
    n=len(ml);g=x[:mid].T@x[:mid]/mid+.003*np.eye(d);rhs=x[:mid].T@y[:mid]/mid
    beta=np.zeros((n,d+1))
    for k in range(n):
        m=ml[k];beta[k,:-1][m]=np.linalg.solve(g[np.ix_(m,m)],rhs[m])
    X=torch.tensor(x,dtype=torch.float32);Y=torch.tensor(y,dtype=torch.float32)
    ml=torch.tensor(ml,dtype=torch.float32);mn=torch.tensor(mn,dtype=torch.float32)
    ivec=torch.tensor(np.eye(max(src)+1)[src].T,dtype=torch.float32)
    preds=[];valls=[]
    for seed in seeds:
        rng=torch.Generator().manual_seed(seed)
        def init(r,c):
            return (torch.randn(r,c,generator=rng)*math.sqrt(2/r)).repeat(n,1,1)
        params=[torch.tensor(beta,dtype=torch.float32),init(d,a)*mn[:,:,None],torch.zeros(n,1,a),init(a,b),torch.zeros(n,1,b),init(b,1)*.05,torch.zeros(n,1)]
        for z in params:z.requires_grad_()
        m1=[torch.zeros_like(z) for z in params];m2=[torch.zeros_like(z) for z in params]
        def net(v):
            w,U,c,V,e,r,z=params
            h=torch.relu(torch.bmm(v[None].expand(n,-1,-1),U*mn[:,:,None])+c)
            h=torch.relu(torch.bmm(h,V)+e)
            return (w[:,:-1]*ml)@v.T+w[:,-1:]+torch.bmm(h,r).squeeze(-1)+z
        best=torch.full((n,),float('inf'));saved=[torch.empty_like(z) for z in params]
        for it in range(1,73):
            ix=torch.randint(mid,(80,),generator=rng)
            mse=(net(X[ix])-Y[ix]).square().mean(1)
            norm=(params[1].square().sum(-1)@ivec.T+1e-10).sqrt().sum(1)
            obj=mse+.003*params[0][:,:-1].square().sum(1)+.0008*norm
            obj.sum().backward()
            with torch.no_grad():
                rate=.005*(1-.8*(it/72)**2)
                for w,u,v in zip(params,m1,m2):
                    u.lerp_(w.grad,.1);v.mul_(.999).addcmul_(w.grad,w.grad,value=.001)
                    w.addcdiv_(u,v.sqrt().add_(1e-8),value=-rate*math.sqrt(1-.999**it)/(1-.9**it))
                    w.grad=None
                if it%24==0:
                    err=(net(X[mid:va])-Y[mid:va]).square().mean(1)
                    imp=err<best
                    for z,q in zip(params,saved):q[imp]=z[imp]
                    best[imp]=err[imp]
        with torch.no_grad():
            params=saved
            pred=torch.cat([net(v) for v in X[va:].split(512)],dim=1)
            preds.append((pred-Y[va:]).square().numpy());valls.append(best.numpy())
    assert np.isfinite(preds).all()
    return np.mean(valls,0),np.mean(preds,0)
