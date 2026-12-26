"""Read-only, allowlisted MT5 portfolio serialization. No execution or login methods."""
from datetime import datetime, timezone
import math


def number(value):
    if isinstance(value,bool) or value is None:return None
    try:
        result=float(value)
        return result if math.isfinite(result) else None
    except (ValueError,TypeError,OverflowError):return None


def stamp(value):
    seconds=number(value)
    if not seconds:return None
    try:return datetime.fromtimestamp(seconds,timezone.utc).isoformat()
    except (ValueError,OverflowError,OSError):return None


def account_fields(account):
    fields={k:number(getattr(account,k,None)) for k in
            ("balance","equity","profit","margin","margin_free","margin_level","leverage")}
    currency=getattr(account,"currency",None)
    fields["currency"]=str(currency)[:16] if isinstance(currency,str) else None
    return fields


def rows(items,kind):
    result=[]
    sides=({0:"BUY",1:"SELL"} if kind=="positions" else
           {0:"BUY",1:"SELL",2:"BUY LIMIT",3:"SELL LIMIT",4:"BUY STOP",5:"SELL STOP",
            6:"BUY STOP LIMIT",7:"SELL STOP LIMIT"})
    for item in items:
        ticket=getattr(item,"ticket",None)
        symbol=getattr(item,"symbol",None)
        row={"ticket":str(ticket) if isinstance(ticket,int) else None,
             "symbol":symbol[:128] if isinstance(symbol,str) else None,
             "side":sides.get(getattr(item,"type",None),"OTHER"),
             "time_utc":stamp(getattr(item,"time",None) if kind=="positions" else getattr(item,"time_setup",None))}
        keys=(("volume","price_open","price_current","sl","tp","profit","swap") if kind=="positions" else
              ("volume_initial","volume_current","price_open","price_current","sl","tp"))
        row.update({k:number(getattr(item,k,None)) for k in keys})
        result.append(row)
    return result
