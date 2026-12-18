"""All write paths serialize the eligibility check, mutation and audit."""
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from threading import Lock
from typing import Annotated
from weakref import WeakValueDictionary
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import db, read

router = APIRouter()
Actor = Annotated[sqlite3.Row, Depends(db.actor)]
Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[!-~]{1,128}$")]


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(default="", max_length=100)


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def audit(conn, actor, certificate_id, action, at):
    conn.execute(
        """INSERT INTO audit(tenant_id,actor_id,certificate_id,action,at)
           VALUES (?,?,?,?,?)""",
        (actor["tenant_id"], actor["id"], certificate_id, action, at),
    )


def issue_one(conn, actor, course_id, learner):
    outcome = {
        "learner_id": learner["id"], "learner_name": learner["name"],
        "result": "skipped", "reason": None, "serial": None,
    }
    if not learner["completed"]:
        return {**outcome, "reason": "incomplete"}
    if learner["certified"]:
        return {**outcome, "reason": "already_certified"}

    serial = uuid4().hex.upper()
    at = utc_now()
    conn.execute("SAVEPOINT learner")
    created = conn.execute(
        """INSERT INTO certificates(tenant_id,course_id,learner_id,serial,issued_at,issue_date,status)
           VALUES (?,?,?,?,?,?,'valid') ON CONFLICT(serial) DO NOTHING""",
        (actor["tenant_id"], course_id, learner["id"], serial, at, db.issue_date(at, actor["tz"])),
    )
    # A serial collision can be retried with a new key. Other DB errors, including
    # an unavailable audit log, must abort the entire transaction.
    if not created.rowcount:
        conn.execute("ROLLBACK TO learner")
        conn.execute("RELEASE learner")
        return {**outcome, "result": "failed", "reason": "issue_failed"}
    audit(conn, actor, created.lastrowid, "issued", at)
    conn.execute("RELEASE learner")
    return {**outcome, "result": "issued", "serial": serial}


def require_course(conn, tenant, course_id):
    if not 0 < course_id < 2**63 or not conn.execute(
        "SELECT 1 FROM courses WHERE tenant_id=? AND id=?", (tenant, course_id)
    ).fetchone():
        raise HTTPException(404, "未找到资源")


def replay(conn, course_id, scope, fingerprint):
    require_course(conn, scope[0], course_id)
    previous = conn.execute(
        "SELECT fingerprint,result_json FROM operations WHERE tenant_id=? AND actor_id=? AND key=?",
        scope,
    ).fetchone()
    if previous is None:
        return None
    if previous["fingerprint"] != fingerprint:
        raise HTTPException(409, "该幂等键已用于其他请求")
    return json.loads(previous["result_json"])


# Only coordinate live requests in this worker. The database remains authoritative.
# Weak entries disappear when the last owner/waiter releases its reference.
_inflight = WeakValueDictionary()
_registry_lock = Lock()


def operation_lock(scope):
    with _registry_lock:
        return _inflight.setdefault(scope, Lock())


@router.post("/courses/{id}/issue")
def issue(id: int, actor: Actor, key: Key, batch: Batch):
    tenant = actor["tenant_id"]
    scope = (tenant, actor["id"], key)
    fingerprint = hashlib.sha256(json.dumps(
        [id, batch.model_dump(exclude_unset=True)], sort_keys=True
    ).encode()).hexdigest()
    # Wait outside SQLite so a slow first issue cannot exhaust a duplicate's
    # busy timeout. Validate the course before waiting on another request.
    with closing(db.connect()) as conn:
        require_course(conn, tenant, id)
    with operation_lock(scope):
        return issue_serialized(actor, id, scope, fingerprint)


def issue_serialized(actor, id, scope, fingerprint):
    tenant = actor["tenant_id"]
    # A committed result stays immutable and readable during unrelated WAL writes.
    with closing(db.connect()) as conn:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        result = replay(conn, id, scope, fingerprint)
        if result is not None:
            return result
    with db.transaction() as conn:
        # A competing first writer may have committed while we waited for the lock.
        result = replay(conn, id, scope, fingerprint)
        if result is not None:
            return result

        op = conn.execute(
            """INSERT INTO operations(tenant_id,actor_id,key,fingerprint,result_json)
               VALUES (?,?,?,?,'{}')""", (*scope, fingerprint)
        ).lastrowid
        learners = conn.execute(
            """SELECT l.id,l.name,e.completed,c.id AS certified FROM enrollments e
               JOIN learners l ON e.tenant_id=l.tenant_id AND e.learner_id=l.id
               LEFT JOIN certificates c ON c.tenant_id=e.tenant_id
                   AND c.course_id=e.course_id AND c.learner_id=e.learner_id AND c.status='valid'
               WHERE e.tenant_id=? AND e.course_id=? ORDER BY e.learner_id""",
            (tenant, id),
        ).fetchall()
        result = {"operation_id": op, "outcomes": [
            issue_one(conn, actor, id, learner) for learner in learners
        ]}
        conn.execute(
            "UPDATE operations SET result_json=? WHERE tenant_id=? AND id=?",
            (json.dumps(result), tenant, op),
        )
        return result


async def no_body(request: Request):
    if await request.body():
        raise HTTPException(422, "撤销请求不接受正文")


@router.post("/certificates/{id}/revoke", dependencies=[Depends(no_body)])
def revoke(id: int, actor: Actor):
    if not 0 < id < 2**63:
        raise HTTPException(404, "未找到资源")
    tenant = actor["tenant_id"]
    with db.transaction() as conn:
        changed = conn.execute(
            """UPDATE certificates SET status='revoked'
               WHERE tenant_id=? AND id=? AND status='valid'""", (tenant, id),
        ).rowcount
        if changed:
            audit(conn, actor, id, "revoked", utc_now())
        return read.get_certificate(conn, tenant, id)
