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
        assert all(x["result"] == "skipped" for x in retry["outcomes"])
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
        print("restart: replay identical, no reissue, audit", actions)
