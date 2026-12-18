"""Verify the two sides of the API against the same persistent database."""
import csv
from contextlib import closing
from io import StringIO

from fastapi.testclient import TestClient

from backend import db
from backend.main import app


def test_restart_and_replay(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "restart.sqlite"))
    headers = {"X-Actor": "alice@east.test", "Idempotency-Key": "restart"}
    url = "/api/courses/1/issue"
    with TestClient(app, headers=headers) as first:
        batch = first.post(url, json={}).raise_for_status().json()
        issued = [row for row in batch["outcomes"] if row["result"] == "issued"]
        assert len(issued) == 2
        serial = issued[0]["serial"]
        rows = first.get("/api/certificates", params={"q": serial}).json()
        assert rows["total"] == 1
        cert_id = rows["items"][0]["id"]
        path = f"/api/certificates/{cert_id}"
        assert first.post(path + "/revoke").json()["status"] == "revoked"

    with TestClient(app, headers=headers) as again:
        assert again.get(path).json()["status"] == "revoked"
        assert again.post(url, json={}).json() == batch
        retry = again.post(url, headers={"Idempotency-Key": "new"}, json={}).json()
        replacements = [x for x in retry["outcomes"] if x["result"] == "issued"]
        assert len(replacements) == 1
        assert replacements[0]["learner_id"] == issued[0]["learner_id"]
        assert replacements[0]["serial"] != serial
        assert again.post(url, json={}).json() == batch
        assert again.post(path + "/revoke").json()["status"] == "revoked"
        assert again.get("/api/certificates", params={"course_id": 1, "q": serial}).json()["total"] == 0
        assert again.get("/api/certificates", params={"q": serial}).json()["total"] == 1
        replacement = again.get("/api/certificates", params={
            "course_id": 1, "q": replacements[0]["serial"]
        }).json()["items"][0]
        assert replacement["status"] == "valid" and replacement["id"] != cert_id
        export = again.get("/api/certificates/export", params={"q": serial})
        assert [r["serial"] for r in csv.DictReader(StringIO(export.text))] == [serial]
        bob = {"X-Actor": "bob@west.test"}
        assert again.get(path, headers=bob).status_code == 404
        assert again.get("/api/certificates", headers=bob, params={"q": serial}).json()["total"] == 0
    with closing(db.connect()) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        actions = [r[0] for r in conn.execute(
            "SELECT action FROM audit WHERE certificate_id=? ORDER BY id", (cert_id,)
        )]
        assert actions == ["issued", "revoked"]
        print("restart: replay identical, one replacement and intact old, audit", actions)

def test_a2_uncommitted_same_worker_past_sqlite_timeout(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from backend import write

    first_entered, release, duplicate_entered = Event(), Event(), Event()
    original_issue = write.issue_one
    original_lock = write.operation_lock

    def hold_first(*args):
        first_entered.set()
        assert release.wait(15)
        return original_issue(*args)

    def watch_lock(scope):
        if first_entered.is_set():
            duplicate_entered.set()
        return original_lock(scope)

    monkeypatch.setattr(write, "issue_one", hold_first)
    monkeypatch.setattr(write, "operation_lock", watch_lock)
    headers = {"X-Actor": "alice@east.test", "Idempotency-Key": "slow"}

    def send():
        return client.post("/api/courses/1/issue", json={}, headers=headers)

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(send)
        try:
            assert first_entered.wait(3)
            duplicate = pool.submit(send)
            assert duplicate_entered.wait(3)
            assert not duplicate.done()
            # Hold beyond the real SQLite busy timeout. No caller can see dirty data.
            assert not release.wait(6.5)
            assert not duplicate.done()
            with closing(db.connect()) as conn:
                assert conn.execute("SELECT COUNT(*) FROM operations").fetchone()[0] == 0
        finally:
            release.set()
        a, b = first.result(), duplicate.result()
    assert a.status_code == b.status_code == 200 and a.json() == b.json()
    with closing(db.connect()) as conn:
        assert [conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("operations", "certificates", "audit")] == [1, 4, 4]
    print("A2: same worker, 6.5s uncommitted, 200/200 identical, one operation")
