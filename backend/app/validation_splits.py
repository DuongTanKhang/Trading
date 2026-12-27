"""Chronological evaluation utilities for comparable research variants."""
from itertools import combinations
from math import log
from statistics import mean


def chronological_folds(rows, embargo_msc=0):
    """Purge overlapping journeys and embargo each boundary. Never shuffle."""
    if embargo_msc<0:raise ValueError("INVALID_EMBARGO")
    rows=sorted(rows,key=lambda r:(r["opened"],r["closed_at"]))
    n=len(rows);bounds=(0,n*2//5,n*3//5,n*4//5,n)
    out=[];end=None
    for name,a,b in zip(("development","validation","holdout","forward"),bounds,bounds[1:]):
        part=[r for r in rows[a:b] if r["closed_at"]>=r["opened"] and
              (end is None or r["opened"]>end+embargo_msc)]
        if part:end=max(r["closed_at"] for r in part)
        out.append((name,part))
    return out


def cscv_pbo(block_returns):
    """CSCV estimate for aligned block returns of comparable, predeclared variants."""
    if not 4<=len(block_returns)<=12 or len(block_returns)%2:
        raise ValueError("EVEN_ALIGNED_BLOCKS_REQUIRED")
    width=len(block_returns[0])
    if width<2 or any(len(r)!=width for r in block_returns):raise ValueError("ALIGNED_VARIANTS_REQUIRED")
    from .position_sizing import D
    blocks=[[float(D(x)) for x in row] for row in block_returns]
    n=len(blocks);fail=total=0
    for selected in combinations(range(n),n//2):
        train=set(selected);test=set(range(n))-train
        ins=[mean(blocks[i][j] for i in train) for j in range(width)]
        outs=[mean(blocks[i][j] for i in test) for j in range(width)]
        winner=max(range(width),key=lambda j:(ins[j],-j))
        # Midrank avoids treating equal outcomes as distinct evidence.
        rank=1+sum(v<outs[winner] for v in outs)+.5*(sum(v==outs[winner] for v in outs)-1)
        relative=rank/(width+1)
        logit=log(relative/(1-relative))
        fail+=logit<=0;total+=1
    return {"pbo":fail/total,"splits":total,"variants":width,"blocks":n}
