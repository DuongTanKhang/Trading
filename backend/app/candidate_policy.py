"""Deterministic causal selection. Rank never uses volume, profit or a confidence score."""
from .auto_mtf import SETUP, ENTRY

VERSION="causal-method-policy-2.0"


def ranked_choices(choices, votes):
    eligible=[]
    for item in choices:
        candidate,zone,reaction,rows,config,runtime=item
        direction=1 if candidate.direction=="BUY" else -1
        method_research=getattr(candidate,"entry_rule_version","")=="method-entry-research-1.0"
        if getattr(candidate,"scalp_variant","") or method_research:
            if not candidate.entry_confirmation_id:continue
        elif direction not in votes or -direction in votes:continue
        if runtime.status not in ("TRIGGERED","CONFIRMED"):continue
        if not all(c.get("passed") is True for c in candidate.conditions if c.get("required",True)):continue
        if getattr(candidate,"scalp_variant","") or method_research:
            from .trading_styles import get_style_policy
            entry_tfs=get_style_policy(candidate.trading_style).entry_tfs if candidate.trading_style else ("M1","M3","M5")
            rank=(candidate.entry_evidence.get("closed_at_msc",0),
                  config["setup_timeframe"]=="M5", -entry_tfs.index(candidate.entry_timeframe),candidate.id)
            eligible.append((rank,item));continue
        # Confirmation, causal entry recency, then fixed timeframe tie-breaks.
        if getattr(candidate,"trading_style",""):
            from .trading_styles import get_style_policy
            if candidate.trading_style=="SWING" and votes.count(direction)<2:continue
            p=get_style_policy(candidate.trading_style)
            rank=(runtime.status=="CONFIRMED",-p.setup_tfs.index(config["setup_timeframe"]),
                  -p.entry_tfs.index(candidate.entry_timeframe),candidate.entry_bar_msc,candidate.id)
        else:
            rank=(runtime.status=="CONFIRMED",candidate.entry_bar_msc,
                  -SETUP.index(config["setup_timeframe"]),ENTRY.index(candidate.entry_timeframe),candidate.id)
        eligible.append((rank,item))
    return [item for _,item in sorted(eligible,key=lambda row:row[0],reverse=True)]


def select_choice(choices,votes):
    ranked=ranked_choices(choices,votes)
    return ranked[0] if ranked else None
