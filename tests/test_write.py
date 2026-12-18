"""Verify replay and audit invariants against the actual per-test SQLite file."""
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from types import SimpleNamespace

import pytest

from backend import db, seed, write

ALICE = {"X-Actor": "alice@east.test"}
BOB = {"X-Actor": "bob@west.test"}
REVOKE = "/api/certificates/1/revoke"


def issue(client, course=1, actor=ALICE, key="batch", **body):
    return client.post(
        f"/api/courses/{course}/issue", json=body,
        headers={**actor, "Idempotency-Key": key},
    )


def rows(sql):
    with closing(db.connect()) as conn:
        return [tuple(r) for r in conn.execute(sql)]


def snapshot():
    return {t: rows(f"SELECT * FROM {t} ORDER BY id") for t in ("certificates", "operations", "audit")}


def test_a1_no_cross_tenant_writes(client):
    before = snapshot()
    assert issue(client, actor=BOB).status_code == 404
    assert client.post(REVOKE, headers=BOB).status_code == 404
    assert snapshot() == before
    assert issue(client).status_code == 200
    # Tenant scope takes precedence over a colliding idempotency key.
    assert issue(client, course=2).status_code == 404
    assert issue(client, course=2, actor=BOB).status_code == 200
    assert rows("SELECT tenant_id,actor_id,key FROM operations ORDER BY id") == [
        (1, 1, "batch"), (2, 2, "batch"),
    ]


@pytest.mark.parametrize("workers", [1, 8], ids=["sequential", "concurrent"])
def test_a2_replay_a4_outcomes(client, workers):
    barrier = Barrier(workers)

    def send(_):
        barrier.wait(timeout=5)
        return issue(client)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        responses = list(pool.map(send, range(workers)))
    responses.append(issue(client))
    result = responses[0].json()
    assert all(r.status_code == 200 and r.json() == result for r in responses)
    assert [json.loads(r[0]) for r in rows("SELECT result_json FROM operations")] == [result]
    assert [(o["learner_id"], o["result"], o["reason"], bool(o["serial"]))
            for o in result["outcomes"]] == [
        (1, "skipped", "already_certified", False),
        (3, "issued", None, True),
        (4, "issued", None, True),
        (5, "skipped", "incomplete", False),
    ]
    assert rows("""SELECT c.learner_id,COUNT(*),a.actor_id, a.at=c.issued_at
                   FROM certificates c JOIN audit a ON a.certificate_id=c.id
                   AND a.tenant_id=c.tenant_id WHERE c.tenant_id=1 AND a.action='issued'
                   GROUP BY c.learner_id ORDER BY c.learner_id""") == [
        (1, 1, 1, 1), (3, 1, 1, 1), (4, 1, 1, 1),
    ]
    before = snapshot()
    db.init_db()
    seed.seed()
    assert issue(client).json() == result
    assert snapshot() == before


def test_a3_course_and_body_conflict(client):
    first = issue(client, note="原始")
    assert first.status_code == 200
    before = snapshot()
    assert issue(client, course=3, note="原始").status_code == 409
    assert issue(client, note="修改").status_code == 409
    assert issue(client, note="原始").json() == first.json()
    assert snapshot() == before


def test_a4_recoverable_collision_and_new_key(client, monkeypatch):
    # Force just the first eligible learner's serial to collide with the seed.
    with monkeypatch.context() as patch:
        serials = iter([SimpleNamespace(hex="E-000001"), write.uuid4()])
        patch.setattr(write, "uuid4", lambda: next(serials))
        result = issue(client).json()
    failed = result["outcomes"][1]
    assert (failed["result"], failed["reason"], failed["serial"]) == ("failed", "issue_failed", None)
    assert result["outcomes"][2]["result"] == "issued"
    assert rows("SELECT learner_id FROM certificates WHERE tenant_id=1 ORDER BY 1") == [(1,), (4,)]
    assert rows("SELECT COUNT(*) FROM audit WHERE tenant_id=1") == [(2,)]
    assert issue(client).json() == result
    retry = issue(client, key="retry").json()
    assert [r["learner_id"] for r in retry["outcomes"] if r["result"] == "issued"] == [3]
    assert rows("SELECT COUNT(*) FROM audit WHERE tenant_id=1") == [(3,)]


def test_a7_once_and_no_reissue(client):
    first = client.post(REVOKE, headers=ALICE)
    assert first.status_code == 200 and first.json()["status"] == "revoked"
    assert client.post(REVOKE, headers=ALICE).json() == first.json()
    assert issue(client).json()["outcomes"][0]["reason"] == "already_certified"
    assert rows("SELECT id,status FROM certificates WHERE learner_id=1") == [(1, "revoked")]
    assert rows("""SELECT tenant_id,actor_id,action FROM audit WHERE certificate_id=1
                   ORDER BY id""") == [(1, 1, "issued"), (1, 1, "revoked")]


def test_audit_failure_rolls_back_both_mutations(client):
    before = snapshot()
    with db.transaction() as conn:
        conn.execute("""CREATE TRIGGER reject_audit BEFORE INSERT ON audit
                        WHEN NEW.action='revoked' OR NEW.certificate_id=4
                        BEGIN SELECT RAISE(ABORT, 'test audit failure'); END""")
    assert issue(client).status_code == 500
    assert snapshot() == before
    assert client.post(REVOKE, headers=ALICE).status_code == 500
    assert snapshot() == before


def test_write_request_contract(client):
    before = snapshot()
    path = "/api/courses/1/issue"
    assert client.post(path, headers=ALICE, json={}).status_code == 422
    assert issue(client, key="contains space").status_code == 422
    assert issue(client, note="x" * 101).status_code == 422
    assert issue(client, tenant_id=2).status_code == 422
    assert client.post(REVOKE, headers=ALICE, json={}).status_code == 422
    assert snapshot() == before
