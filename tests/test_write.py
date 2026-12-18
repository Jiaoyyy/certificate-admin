"""Verify replay and audit invariants against the actual per-test SQLite file."""
import json
import sqlite3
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


def test_a7_reissue_once_under_two_keys_and_preserve_history(client):
    original = issue(client).json()
    first = client.post(REVOKE, headers=ALICE)
    assert first.status_code == 200 and first.json()["status"] == "revoked"
    before = snapshot()
    assert issue(client).json() == original
    assert snapshot() == before
    barrier = Barrier(2)

    def send(key):
        barrier.wait(timeout=5)
        return issue(client, key=key)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(send, ["new1", "new2"]))
    assert all(response.status_code == 200 for response in responses)
    outcomes = [r.json()["outcomes"] for r in responses]
    assert all([o["learner_id"] for o in batch] == [1, 3, 4, 5] for batch in outcomes)
    assert sorted(batch[0]["result"] for batch in outcomes) == ["issued", "skipped"]
    assert client.post(REVOKE, headers=ALICE).json() == first.json()
    assert issue(client).json() == original
    old, new = rows("SELECT id,serial,status FROM certificates WHERE learner_id=1 ORDER BY id")
    assert old == (1, "E-000001", "revoked")
    assert new[0] != 1 and new[1] != old[1] and new[2] == "valid"
    assert rows("""SELECT a.certificate_id,a.action FROM audit a
                   JOIN certificates c ON c.id=a.certificate_id
                   WHERE c.learner_id=1 ORDER BY a.id""") == [
        (1, "issued"), (1, "revoked"), (new[0], "issued"),
    ]
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        with db.transaction() as conn:
            conn.execute("UPDATE certificates SET status='valid' WHERE id=1")


def test_committed_replay_and_conflicts_do_not_need_writer_lock(client):
    result = issue(client).json()
    before = snapshot()
    with db.transaction():
        replay = issue(client)
        assert replay.status_code == 200 and replay.json() == result
        assert issue(client, note="changed").status_code == 409
        assert issue(client, course=3).status_code == 409
        assert issue(client, actor=BOB).status_code == 404
        assert issue(client, course=2).status_code == 404
    assert snapshot() == before


@pytest.fixture
def legacy(client):
    original = issue(client).json()
    assert client.post(REVOKE, headers=ALICE).status_code == 200
    with closing(db.connect()) as conn:
        conn.executescript("""
            PRAGMA foreign_keys=OFF;
            BEGIN IMMEDIATE;
            CREATE TABLE legacy_certificates (
                id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL,
                course_id INTEGER NOT NULL, learner_id INTEGER NOT NULL,
                serial TEXT NOT NULL UNIQUE, issued_at TEXT NOT NULL, issue_date TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('valid','revoked')),
                UNIQUE(tenant_id,course_id,learner_id), UNIQUE(tenant_id,id),
                FOREIGN KEY(tenant_id,course_id,learner_id)
                    REFERENCES enrollments(tenant_id,course_id,learner_id)
            );
            INSERT INTO legacy_certificates SELECT * FROM certificates;
            DROP TABLE certificates;
            ALTER TABLE legacy_certificates RENAME TO certificates;
            CREATE INDEX certificate_date ON certificates(tenant_id,issue_date,id);
            CREATE INDEX certificate_serial ON certificates(tenant_id,serial);
            COMMIT;
        """)
    return original


def test_migrate_legacy_preserves_rows_and_replay(client, legacy):
    before = snapshot()
    for _ in range(2):
        db.init_db()
        seed.seed()
        assert issue(client).json() == legacy
        assert snapshot() == before
        assert rows("PRAGMA foreign_key_check") == []
        assert rows("PRAGMA foreign_keys") == [(1,)]
        assert len(rows("PRAGMA foreign_key_list(certificates)")) == 3
        assert rows("SELECT name FROM pragma_index_list('certificates') WHERE partial=1") == [
            ("certificate_valid",)
        ]
    assert issue(client, key="replacement").json()["outcomes"][0]["result"] == "issued"
    assert rows("PRAGMA foreign_key_check") == []


def test_migration_failure_after_drop_is_atomic(legacy, monkeypatch):
    before = snapshot()
    schema = rows("SELECT * FROM sqlite_master ORDER BY name")
    conn = db.connect()

    def deny_rename(action, *args):
        if action == sqlite3.SQLITE_ALTER_TABLE:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    conn.set_authorizer(deny_rename)
    with monkeypatch.context() as patch:
        patch.setattr(db, "connect", lambda: conn)
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            db.init_db()
    assert rows("SELECT * FROM sqlite_master ORDER BY name") == schema
    assert snapshot() == before
    assert rows("PRAGMA foreign_key_check") == []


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
