from __future__ import annotations
import os
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import create_engine, MetaData, Table, Column, String, JSON, Text, select, insert
from .data import Candle, synthetic, summarize

DEFAULT_DB = Path(__file__).resolve().parents[1]/"data"/"studio.sqlite"
DEFAULT_DB.parent.mkdir(parents=True, exist_ok=True)
URL=os.getenv("DATABASE_URL", f"sqlite:///{DEFAULT_DB}")
engine=create_engine(URL, pool_pre_ping=True, connect_args={"check_same_thread":False} if URL.startswith("sqlite") else {})
metadata=MetaData()
datasets=Table("datasets",metadata,
    Column("id",String(36),primary_key=True),
    Column("name",String(100),nullable=False),Column("symbol",String(20),nullable=False),
    Column("quote_currency",String(10),nullable=False),Column("source",String(20),nullable=False),
    Column("created_at",String(35),nullable=False),Column("summary",JSON,nullable=False),
    Column("candles",JSON,nullable=False))
runs=Table("backtests",metadata,
    Column("id",String(36),primary_key=True),Column("dataset_id",String(36),nullable=False),
    Column("strategy",String(40),nullable=False),Column("created_at",String(35),nullable=False),
    Column("result",JSON,nullable=False))

def now():return datetime.now(timezone.utc).isoformat()
def init():
    metadata.create_all(engine)
    with engine.begin() as c:
        if c.execute(select(datasets.c.id).where(datasets.c.id=="synthetic-eurusd-1")).first() is None:
            # A deterministic sample only; never claim these are real market quotes.
            samples=synthetic()
            c.execute(insert(datasets).values(id="synthetic-eurusd-1",name="EUR/USD · Synthetic H1",symbol="EURUSD",quote_currency="USD",source="synthetic",created_at=now(),summary=summarize(samples),candles=[asdict(x) for x in samples]))

def dataset_list():
    with engine.connect() as c:
        return [dict(row) for row in c.execute(select(*[x for x in datasets.c if x.name!="candles"]).order_by(datasets.c.created_at.desc())).mappings()]

def load_dataset(dataset_id):
    with engine.connect() as c:
        row=c.execute(select(datasets).where(datasets.c.id==dataset_id)).mappings().first()
    return dict(row) if row else None
def save_dataset(name,symbol,quote_currency,candles,provenance=None):
    item={"id":str(uuid.uuid4()),"name":name,"symbol":symbol,"quote_currency":quote_currency,"source":"uploaded_csv","created_at":now(),"summary":{**summarize(candles),"provenance":provenance or {}}}
    with engine.begin() as c:c.execute(insert(datasets).values(**item,candles=[asdict(x) for x in candles]))
    return item
def save_run(result):
    id=str(uuid.uuid4())
    created=now()
    with engine.begin() as c:c.execute(insert(runs).values(id=id,dataset_id=result["config"]["dataset_id"],strategy=result["config"]["strategy"],created_at=created,result=result))
    return {**result,"id":id,"created_at":created}
def list_runs():
    with engine.connect() as c:
        rows=c.execute(select(runs).order_by(runs.c.created_at.desc()).limit(30)).mappings()
        return [{"id":r["id"],"created_at":r["created_at"],"dataset_id":r["dataset_id"],"strategy":r["strategy"],"metrics":r["result"]["metrics"],"dataset":r["result"]["dataset"],"segment":r["result"]["config"]["segment"]} for r in rows]
def get_run(id):
    with engine.connect() as c:r=c.execute(select(runs).where(runs.c.id==id)).mappings().first()
    return {**r["result"],"id":r["id"],"created_at":r["created_at"]} if r else None
