"""Bounded, batched observation persistence. This thread never accesses MT5."""
from queue import Queue, Empty, Full
from threading import Thread, Event, Lock
from .analysis_trace import stable_id

class ObservationWriter:
    def __init__(self,store,capacity=512):
        self.store=store
        self.queue=Queue(maxsize=capacity)
        self.lock=Lock()
        self.gaps={}
        self.invalid_scopes=set()
        self.closed=False
        self.thread=Thread(target=self.run,name="bot-observations",daemon=True)
        self.thread.start()

    def gap(self,item):
        scope,slot,symbol,uid,_=item
        key=(scope,slot,symbol)
        with self.lock:
            self.gaps[key]=True
            self.invalid_scopes.add(key)

    def has_gap(self,scope,slot,symbol):
        with self.lock:return (scope,slot,symbol) in self.invalid_scopes

    def offer(self,scope,slot,symbol,uid,payload):
        item=(scope,slot,symbol,uid,payload)
        if self.closed:return False
        try:self.queue.put_nowait(item);return True
        except Full:self.gap(item);return False

    def run(self):
        while True:
            try:first=self.queue.get(timeout=.5)
            except Empty:
                self.write_gaps()
                continue
            batch=[first]
            while len(batch)<64:
                try:batch.append(self.queue.get_nowait())
                except Empty:break
            stop=False;rows=[]
            for item in batch:
                if item is None:stop=True
                elif isinstance(item,Event):pass
                else:rows.append(item)
            if rows:
                try:
                    with self.store.db() as c:
                        for scope,slot,symbol,uid,payload in rows:
                            self.store._append(c,scope,slot,symbol,"observation",uid,payload)
                except Exception:
                    for item in rows:self.gap(item)
            self.write_gaps()
            for item in batch:
                if isinstance(item,Event):item.set()
                self.queue.task_done()
            if stop:return

    def write_gaps(self):
        with self.lock:
            pending,self.gaps=self.gaps,{}
        for (scope,slot,symbol) in pending:
            try:
                import time
                at=time.time_ns()//1000000
                self.store.append(scope,slot,symbol,"data_gap",stable_id("observation-gap",scope,slot,symbol,at),
                                  {"time":at,"reason":"OBSERVATION_QUEUE_LOSS"})
            except Exception:
                with self.lock:self.gaps[(scope,slot,symbol)]=True

    def flush(self,timeout=.5):
        if self.closed:return False
        event=Event()
        try:self.queue.put(event,timeout=timeout)
        except Full:return False
        return event.wait(timeout)

    def close(self):
        if self.closed:return
        self.flush()
        self.closed=True
        try:self.queue.put(None,timeout=.5)
        except Full:return
        self.thread.join(timeout=2)
