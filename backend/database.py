from contextlib import contextmanager
import os
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

DB_PATH = Path(
    os.getenv("DB_PATH", str(Path(__file__).resolve().parent / "v50_quant.db"))
)
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

@contextmanager
def conn():
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row

    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()

def init_db():
    # Enable WAL mode once during database initialization.
    wal_conn = sqlite3.connect(DB_PATH, timeout=15)
    try:
        wal_conn.execute("PRAGMA journal_mode=WAL")
    finally:
        wal_conn.close()

    with conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS candles (
        symbol TEXT NOT NULL, timeframe TEXT NOT NULL, timestamp INTEGER NOT NULL,
        open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
        source TEXT NOT NULL DEFAULT 'historical', tick_count INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL, PRIMARY KEY(symbol,timeframe,timestamp))""")

        c.execute("""CREATE INDEX IF NOT EXISTS idx_candle_lookup
        ON candles(symbol,timeframe,timestamp DESC)""")

        c.execute("""CREATE TABLE IF NOT EXISTS import_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, timeframe TEXT,
        requested_count INTEGER, imported_count INTEGER, started_at TEXT,
        completed_at TEXT, status TEXT, message TEXT)""")

def upsert_historical_candles(symbol, timeframe, candles):
    now = datetime.now(timezone.utc).isoformat()
    rows = [(symbol,timeframe,int(x["timestamp"]),float(x["open"]),float(x["high"]),
             float(x["low"]),float(x["close"]),"historical",0,now) for x in candles]
    with conn() as c:
        c.executemany("""INSERT INTO candles VALUES (?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(symbol,timeframe,timestamp) DO UPDATE SET
        open=excluded.open,high=excluded.high,low=excluded.low,close=excluded.close,
        source='historical',updated_at=excluded.updated_at""", rows)
    return len(rows)

def upsert_live_tick(symbol, timeframe, interval, epoch, price):
    bucket = (int(epoch)//interval)*interval
    current = (int(datetime.now(timezone.utc).timestamp())//interval)*interval
    if bucket != current:
        return bucket
    now = datetime.now(timezone.utc).isoformat()
    with conn() as c:
        r = c.execute("""SELECT high,low FROM candles
        WHERE symbol=? AND timeframe=? AND timestamp=?""",
        (symbol,timeframe,bucket)).fetchone()
        if r is None:
            c.execute("""INSERT INTO candles VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (symbol,timeframe,bucket,price,price,price,price,"live",1,now))
        else:
            c.execute("""UPDATE candles SET high=?,low=?,close=?,source='live',
            tick_count=tick_count+1,updated_at=?
            WHERE symbol=? AND timeframe=? AND timestamp=?""",
            (max(r["high"],price),min(r["low"],price),price,now,symbol,timeframe,bucket))
    return bucket

def get_candles(symbol,timeframe,limit=250):
    with conn() as c:
        rows=c.execute("""SELECT timestamp,open,high,low,close,source,tick_count
        FROM candles WHERE symbol=? AND timeframe=?
        ORDER BY timestamp DESC LIMIT ?""",(symbol,timeframe,int(limit))).fetchall()
    result=[]
    for r in reversed(rows):
        x=dict(r)
        x["datetime"]=datetime.fromtimestamp(x["timestamp"],tz=timezone.utc).isoformat()
        result.append(x)
    return result

def record_import(symbol,timeframe,requested,imported,started,status,message=None):
    with conn() as c:
        c.execute("""INSERT INTO import_log
        (symbol,timeframe,requested_count,imported_count,started_at,completed_at,status,message)
        VALUES (?,?,?,?,?,?,?,?)""",
        (symbol,timeframe,requested,imported,started,datetime.now(timezone.utc).isoformat(),status,message))

def database_stats():
    with conn() as c:
        rows=c.execute("""SELECT timeframe,COUNT(*) count,MIN(timestamp) first_timestamp,
        MAX(timestamp) last_timestamp FROM candles WHERE symbol='R_50'
        GROUP BY timeframe ORDER BY timeframe""").fetchall()
    return [dict(r) for r in rows]
