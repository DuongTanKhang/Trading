"""Background research only. No MT5 access and no automatic promotion."""
from concurrent.futures import ThreadPoolExecutor
import threading
from . import strategy_versions, learning_engine
from .analysis_trace import stable_id

_pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix="shadow-research")
_lock=threading.Lock()
_active=set()


def schedule(store,key,baseline):
    identity=(str(store.path),*key,baseline)
    with _lock:
        if identity in _active:return
        _active.add(identity)
    def work():
        try:
            proposals=[p for p in strategy_versions.proposals(store,*key) if p.get("baseline")==baseline]
            if not proposals:
                try:strategy_versions.propose(store,*key,baseline)
                except ValueError as exc:
                    if str(exc)!="INSUFFICIENT_EVIDENCE":raise
                return
            proposal=proposals[0]
            a=learning_engine.eligible_rows(store,*key,baseline)
            b=learning_engine.eligible_rows(store,*key,proposal["candidate"])
            pairs={(r.get("setup_id"),r.get("cohort")) for r in a}&{(r.get("setup_id"),r.get("cohort")) for r in b}
            if len(pairs)<learning_engine.MIN_PAIRS:return
            # A proposal gets one automatic holdout evaluation. Further evaluation is explicit.
            uid="auto-evaluation:"+stable_id(key,proposal["id"])
            if store.get(*key,"evaluation",uid):return
            report=learning_engine.evaluate(store,*key,proposal)
            store.append(*key,"evaluation",uid,{"proposal_id":proposal["id"],"automatic":True,**report})
        except Exception as exc:
            uid="research-error:"+stable_id(identity,type(exc).__name__)
            store.append(*key,"job",uid,{"state":"FAILED","reason":type(exc).__name__})
        finally:
            with _lock:_active.discard(identity)
    _pool.submit(work)
