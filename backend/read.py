"""Tenant-scoped reads. List and export share predicates and deterministic order."""
import csv
import io
import sqlite3
from contextlib import closing
from datetime import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from . import db

router = APIRouter()
Actor = Annotated[sqlite3.Row, Depends(db.actor)]
Sort = Literal["learner_name", "serial", "course_title", "issue_date"]
Order = Literal["asc", "desc"]
SORT_COLUMNS = {
    "learner_name": "l.name",
    "serial": "c.serial",
    "course_title": "k.title",
    "issue_date": "c.issue_date",
}
CSV_FIELDS = ("learner_name", "course_title", "serial", "issue_date")
FIELDS = """SELECT c.id, c.serial, k.title AS course_title, l.name AS learner_name,
                   c.issued_at, c.issue_date, c.status, t.tz """
SOURCE = """FROM certificates c
    JOIN learners l ON l.tenant_id=c.tenant_id AND l.id=c.learner_id
    JOIN courses k ON k.tenant_id=c.tenant_id AND k.id=c.course_id
    JOIN tenants t ON t.id=c.tenant_id
    WHERE c.tenant_id=?"""


def _query(tenant_id: int, q: str, sort: Sort, order: Order, course_id: int | None):
    source = SOURCE
    args = [tenant_id]
    if course_id is not None:
        # Validate before starting the CSV response so a missing course still gives 404.
        with closing(db.connect()) as conn:
            if not 0 < course_id < 2**63 or conn.execute(
                "SELECT 1 FROM courses WHERE tenant_id=? AND id=?", (tenant_id, course_id)
            ).fetchone() is None:
                raise HTTPException(404, "未找到资源")
        # UTC timestamps are stored as YYYY-MM-DDTHH:MM:SSZ. Rank before searching.
        source += """ AND c.id IN (
            SELECT id FROM (
                SELECT id, ROW_NUMBER() OVER (
                    PARTITION BY tenant_id, course_id, learner_id
                    ORDER BY issued_at DESC, id DESC
                ) AS position
                FROM certificates WHERE tenant_id=? AND course_id=?
            ) WHERE position=1
        )"""
        args.extend((tenant_id, course_id))
    if q.strip():
        literal = q.strip().replace("!", "!!").replace("%", "!%").replace("_", "!_")
        source += " AND (l.name LIKE ? ESCAPE '!' OR c.serial LIKE ? ESCAPE '!')"
        args.extend([f"%{literal}%"] * 2)
    direction = "ASC" if order == "asc" else "DESC"
    ordering = f" ORDER BY {SORT_COLUMNS[sort]} COLLATE BINARY {direction}, c.id ASC"
    return source, ordering, args


def _present(row):
    item = dict(row)
    local = datetime.fromisoformat(item["issued_at"]).astimezone(ZoneInfo(item.pop("tz")))
    item["issue_local"] = local.strftime("%Y-%m-%d %H:%M")
    return item


def get_certificate(conn, tenant_id: int, certificate_id: int):
    row = conn.execute(
        FIELDS + SOURCE + " AND c.id=?", (tenant_id, certificate_id)
    ).fetchone()
    if row is None:
        raise HTTPException(404, "未找到资源")
    return _present(row)


@router.get("/courses")
def courses(actor: Actor):
    with closing(db.connect()) as conn:
        rows = conn.execute(
            """SELECT k.id, k.title, COALESCE(SUM(e.completed),0) AS completed_count,
                      COUNT(e.learner_id) AS total_count
               FROM courses k
               LEFT JOIN enrollments e ON e.tenant_id=k.tenant_id AND e.course_id=k.id
               WHERE k.tenant_id=? GROUP BY k.id ORDER BY k.id""",
            (actor["tenant_id"],),
        )
        return [dict(row) for row in rows]


@router.get("/certificates")
def certificates(
    actor: Actor,
    q: str = "",
    sort: Sort = "issue_date",
    order: Order = "desc",
    course_id: int | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    source, ordering, args = _query(actor["tenant_id"], q, sort, order, course_id)
    with closing(db.connect()) as conn:
        conn.execute("BEGIN")  # Both SELECTs must see the same snapshot.
        total = conn.execute("SELECT COUNT(*) " + source, args).fetchone()[0]
        offset = min((page - 1) * page_size, total)
        rows = conn.execute(
            FIELDS + source + ordering + " LIMIT ? OFFSET ?", [*args, page_size, offset]
        )
        items = [_present(row) for row in rows]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def _csv_chunks(source, ordering, args):
    with closing(db.connect()) as conn:
        conn.execute("PRAGMA query_only=ON")
        sql = "SELECT l.name,k.title,c.serial,c.issue_date " + source + ordering
        with closing(conn.execute(sql, args)) as cursor:
            buffer = io.StringIO(newline="")
            writer = csv.writer(buffer)
            writer.writerow(CSV_FIELDS)
            yield buffer.getvalue()
            while rows := cursor.fetchmany(1000):
                buffer.seek(0)
                buffer.truncate()
                writer.writerows(rows)
                yield buffer.getvalue()


@router.get("/certificates/export")
def export(
    actor: Actor,
    q: str = "",
    sort: Sort = "issue_date",
    order: Order = "desc",
    course_id: int | None = None,
):
    return StreamingResponse(
        _csv_chunks(*_query(actor["tenant_id"], q, sort, order, course_id)),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="certificates.csv"'},
    )


@router.get("/certificates/{id}")
def detail(id: int, actor: Actor):
    if not 0 < id < 2**63:
        raise HTTPException(404, "未找到资源")
    with closing(db.connect()) as conn:
        return get_certificate(conn, actor["tenant_id"], id)
