"""模拟外部系统：ERP + CRM。

刻意做得“不听话”：
  - 两套鉴权（API Key / Bearer）、两套分页（keyset / page）、两套响应结构
  - 可注入超时、5xx、429、重复数据、脏数据
这样才能真实演练限流、重试、降级、去重、死信重放，而不是对着理想接口写假代码。
"""
from __future__ import annotations

import asyncio
import random
import sqlite3
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import ORJSONResponse

DB_PATH = Path(__file__).parent / "data.db"
ERP_KEY = "erp-secret-key"
CRM_TOKEN = "crm-token-abc"

CUSTOMER_COUNT = 100_000
LEAD_COUNT = 5_000
DIRTY_COUNT = 30          # 故意留空的 customer_code，用于演示死信

chaos = {"error_rate": 0.0, "slow_ms": 0, "duplicate_rate": 0.0, "rate_limit": False}

app = FastAPI(title="Mock ERP/CRM", default_response_class=ORJSONResponse)


def conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def init_db() -> None:
    c = conn()
    c.execute(
        """CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY,
            customer_code TEXT,
            customer_name TEXT,
            contact_phone TEXT,
            contact_email TEXT,
            region TEXT,
            credit_limit TEXT,
            status INTEGER,
            update_time INTEGER
        )"""
    )
    c.execute(
        """CREATE TABLE IF NOT EXISTS leads (
            lead_id INTEGER PRIMARY KEY,
            lead_name TEXT,
            mobile TEXT,
            stage TEXT,
            owner_name TEXT,
            amount REAL,
            modified_at TEXT
        )"""
    )
    c.commit()

    n = c.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
    if n == 0:
        seed_customers(c)
    n2 = c.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
    if n2 == 0:
        seed_leads(c)
    c.close()


REGIONS = ["华东", "华南", "华北", "西南", "华中", "东北"]
STAGES = ["new", "contacted", "qualified", "proposal", "won", "lost"]


def seed_customers(c: sqlite3.Connection) -> None:
    base_ts = 1_700_000_000_000
    rows = []
    for i in range(1, CUSTOMER_COUNT + 1):
        dirty = i <= DIRTY_COUNT
        rows.append(
            (
                i,
                None if dirty else f"C{i:07d}",
                f"客户企业{i:06d}",
                f"138{i:08d}",
                f"contact{i}@example.com",
                random.choice(REGIONS),
                f"{random.randint(1, 500) * 1000}.00",
                1 if random.random() > 0.1 else 0,
                base_ts + i * 60_000,
            )
        )
    c.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?,?,?,?)", rows)
    c.commit()


def seed_leads(c: sqlite3.Connection) -> None:
    rows = []
    for i in range(1, LEAD_COUNT + 1):
        rows.append(
            (
                i,
                f"线索{i:05d}",
                f"139{i:08d}",
                random.choice(STAGES),
                f"sales{i % 20}",
                round(random.uniform(1000, 200000), 2),
                f"2025-{(i % 12) + 1:02d}-{(i % 28) + 1:02d} 10:{i % 60:02d}:00",
            )
        )
    c.executemany("INSERT INTO leads VALUES (?,?,?,?,?,?,?)", rows)
    c.commit()


@app.on_event("startup")
async def startup() -> None:
    init_db()


# ---------------------------------------------------------------- 故障注入
@app.post("/admin/chaos")
async def set_chaos(
    error_rate: float = 0.0,
    slow_ms: int = 0,
    duplicate_rate: float = 0.0,
    rate_limit: bool = False,
):
    chaos.update(
        error_rate=error_rate, slow_ms=slow_ms, duplicate_rate=duplicate_rate, rate_limit=rate_limit
    )
    return {"ok": True, "chaos": chaos}


@app.get("/admin/chaos")
async def get_chaos():
    return chaos


@app.post("/admin/fix-dirty")
async def fix_dirty():
    """把脏数据的 customer_code 补上，用于演示死信重放成功。"""
    c = conn()
    cur = c.execute("UPDATE customers SET customer_code = 'C' || printf('%07d', id) WHERE customer_code IS NULL")
    c.commit()
    affected = cur.rowcount
    c.close()
    return {"fixed": affected}


@app.post("/admin/make-dirty")
async def make_dirty(count: int = 5):
    """把最近 N 条的 customer_code 置空，用来演示脏数据 -> 死信 -> 重放。"""
    c = conn()
    ids = [r[0] for r in c.execute("SELECT id FROM customers ORDER BY id DESC LIMIT ?", (count,)).fetchall()]
    for i in ids:
        c.execute("UPDATE customers SET customer_code = NULL WHERE id = ?", (i,))
    c.commit()
    c.close()
    return {"dirtied": len(ids)}


@app.get("/admin/stats")
async def stats():
    c = conn()
    total_c = c.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
    total_l = c.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
    dirty = c.execute("SELECT COUNT(*) FROM customers WHERE customer_code IS NULL").fetchone()[0]
    c.close()
    return {"customers": total_c, "leads": total_l, "dirty": dirty}


async def _apply_chaos() -> None:
    if chaos["rate_limit"]:
        raise HTTPException(status_code=429, detail="too many requests")
    if chaos["slow_ms"]:
        await asyncio.sleep(chaos["slow_ms"] / 1000)
    if chaos["error_rate"] and random.random() < chaos["error_rate"]:
        raise HTTPException(status_code=500, detail="injected upstream error")


def _maybe_duplicate(items: list[dict]) -> list[dict]:
    rate = chaos["duplicate_rate"]
    if rate <= 0 or not items:
        return items
    extra = [dict(x) for x in items[: max(1, int(len(items) * rate))]]
    return items + extra


# ---------------------------------------------------------------- ERP：keyset 分页
@app.get("/api/erp/customers")
async def erp_customers(
    since: int | None = Query(None, description="update_time 水位（毫秒）"),
    after_id: int | None = Query(None, description="主键游标"),
    limit: int = Query(200, le=500),
    x_api_key: str | None = Header(None, alias="X-API-Key"),
):
    if x_api_key != ERP_KEY:
        raise HTTPException(status_code=401, detail="invalid api key")

    await _apply_chaos()

    c = conn()
    where = []
    args: list = []
    if since is not None:
        where.append("update_time >= ?")
        args.append(since)
    if after_id is not None:
        where.append("id > ?")
        args.append(after_id)
    clause = (" WHERE " + " AND ".join(where)) if where else ""

    rows = c.execute(
        f"SELECT * FROM customers{clause} ORDER BY id LIMIT ?", [*args, limit]
    ).fetchall()
    total = c.execute(f"SELECT COUNT(*) FROM customers{clause}", args).fetchone()[0]
    c.close()

    items = [
        {
            "id": r["id"],
            "customer_code": r["customer_code"],
            "customer_name": r["customer_name"],
            "contact": {"phone": r["contact_phone"], "email": r["contact_email"]},
            "region": r["region"],
            "credit_limit": r["credit_limit"],
            "status": r["status"],
            "update_time": r["update_time"],
        }
        for r in rows
    ]
    return {"code": 0, "msg": "ok", "data": {"list": _maybe_duplicate(items), "total": total}}


@app.get("/api/erp/customers/{cid}")
async def erp_customer_detail(cid: int, x_api_key: str | None = Header(None, alias="X-API-Key")):
    if x_api_key != ERP_KEY:
        raise HTTPException(status_code=401, detail="invalid api key")
    c = conn()
    r = c.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone()
    c.close()
    if r is None:
        raise HTTPException(status_code=404, detail="not found")
    return {
        "code": 0,
        "data": {
            "id": r["id"],
            "customer_code": r["customer_code"],
            "customer_name": r["customer_name"],
            "contact": {"phone": r["contact_phone"], "email": r["contact_email"]},
            "region": r["region"],
            "credit_limit": r["credit_limit"],
            "status": r["status"],
            "update_time": r["update_time"],
        },
    }


# ---------------------------------------------------------------- CRM：page 分页
@app.get("/api/crm/leads")
async def crm_leads(
    page: int = Query(0, ge=0),
    page_size: int = Query(200, le=500),
    authorization: str | None = Header(None),
):
    if authorization != f"Bearer {CRM_TOKEN}":
        raise HTTPException(status_code=401, detail="invalid token")

    await _apply_chaos()

    c = conn()
    rows = c.execute(
        "SELECT * FROM leads ORDER BY lead_id LIMIT ? OFFSET ?", (page_size, page * page_size)
    ).fetchall()
    total = c.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
    c.close()

    records = [
        {
            "leadId": r["lead_id"],
            "leadName": r["lead_name"],
            "mobile": r["mobile"],
            "stage": r["stage"],
            "owner": {"name": r["owner_name"]},
            "amount": r["amount"],
            "modifiedAt": r["modified_at"],
        }
        for r in rows
    ]
    return {"success": True, "result": {"records": _maybe_duplicate(records), "total": total}}


# ---------------------------------------------------------------- 模拟“数据变更”
@app.post("/api/erp/update")
async def erp_update(count: int = 10, since_ms: int | None = None):
    """把最近 N 条记录的 update_time 推到当前时刻，用于演示增量同步。"""
    import time

    now = int(time.time() * 1000)
    c = conn()
    ids = [r[0] for r in c.execute("SELECT id FROM customers ORDER BY id DESC LIMIT ?", (count,)).fetchall()]
    for i in ids:
        c.execute("UPDATE customers SET update_time = ? WHERE id = ?", (now, i))
    c.commit()
    c.close()
    return {"updated": len(ids), "watermark": now}


@app.post("/api/erp/append")
async def erp_append(count: int = 5):
    """追加新客户，模拟上游新增数据。"""
    import time

    now = int(time.time() * 1000)
    c = conn()
    max_id = c.execute("SELECT MAX(id) FROM customers").fetchone()[0]
    for i in range(1, count + 1):
        c.execute(
            "INSERT INTO customers VALUES (?,?,?,?,?,?,?,?,?)",
            (
                max_id + i,
                f"C{max_id + i:07d}",
                f"新增客户{max_id + i}",
                f"137{max_id + i:08d}",
                f"new{max_id + i}@example.com",
                random.choice(REGIONS),
                "10000.00",
                1,
                now,
            ),
        )
    c.commit()
    c.close()
    return {"appended": count, "watermark": now}
