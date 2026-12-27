"""Deterministic causal selection. Rank never uses volume, profit or a confidence score."""
from .auto_mtf import SETUP, ENTRY

VERSION="causal-method-policy-2.0"


def ranked_choices(choices, votes):
    eligible=[]
    for item in choices:
        candidate,zone,reaction,rows,config,runtime=item
        direction=1 if candidate.direction=="BUY" else -1
        if direction not in votes or -direction in votes:continue
        if runtime.status not in ("TRIGGERED","CONFIRMED"):continue
        if not all(c.get("passed") is True for c in candidate.conditions if c.get("required",True)):continue
        # Confirmation, causal entry recency, then fixed timeframe tie-breaks.
        rank=(runtime.status=="CONFIRMED",candidate.entry_bar_msc,
              -SETUP.index(config["setup_timeframe"]),ENTRY.index(candidate.entry_timeframe),candidate.id)
        eligible.append((rank,item))
    return [item for _,item in sorted(eligible,key=lambda row:row[0],reverse=True)]


def select_choice(choices,votes):
    ranked=ranked_choices(choices,votes)
    return ranked[0] if ranked else None
