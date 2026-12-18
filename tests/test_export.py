"""Verify the actual wire response, including the final byte, over localhost HTTP."""
import csv
import io
import platform
import socket
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from threading import Thread
from time import monotonic, sleep

import httpx
import uvicorn

from backend import db

ALICE = {"X-Actor": "alice@east.test"}
HEADER = ["learner_name", "course_title", "serial", "issue_date"]
EXPORT = "/api/certificates/export"


def test_csv_escaping_and_no_matches(client):
    name = '李, "Alex"\r\nLee'
    with db.transaction() as conn:
        conn.execute("UPDATE learners SET name=? WHERE id=1", (name,))
        conn.execute("UPDATE certificates SET status='revoked' WHERE id=1")
    response = client.get(EXPORT, headers=ALICE, params={"q": "lee"})
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert "certificates.csv" in response.headers["content-disposition"]
    assert list(csv.reader(io.StringIO(response.text))) == [
        HEADER, [name, "Safety 101", "E-000001", "2026-01-11"]
    ]
    empty = client.get(EXPORT, headers=ALICE, params={"q": "absent"})
    assert list(csv.reader(io.StringIO(empty.text))) == [HEADER]


@contextmanager
def live_server():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        cfg = uvicorn.Config("backend.main:app", log_level="error", ws="none")
        server = uvicorn.Server(cfg)
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 10
            while not server.started:
                assert thread.is_alive() and monotonic() < deadline, "服务启动失败"
                sleep(0.01)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()


def test_a6_large_http_export(client, tmp_path, monkeypatch):
    # The client fixture owns a separate quick-start database.
    def quick_counts():
        with closing(db.connect()) as conn:
            return tuple(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                         for table in ("certificates", "learners", "audit"))

    baseline = quick_counts()
    large = tmp_path / "large.sqlite"
    subprocess.run([sys.executable, "-m", "backend.seed", "--large", "--db", str(large)], check=True)
    assert quick_counts() == baseline
    with closing(sqlite3.connect(large)) as conn:
        assert conn.execute(
            "SELECT tenant_id, COUNT(*) FROM certificates GROUP BY tenant_id ORDER BY tenant_id"
        ).fetchall() == [(1, 100000), (2, 1)]
    print(platform.platform(), sys.version.split()[0], "SQLite", sqlite3.sqlite_version,
          "quick before/after", baseline, quick_counts())

    monkeypatch.setenv("DB_PATH", str(large))
    params = {"q": "Lee", "sort": "issue_date", "order": "desc"}
    # Independent oracle: serial n follows increasing ID; every tenth learner is a nonmatch.
    expected = [["Alex Lee", "Safety 101", f"E-{n:06d}", "2026-01-11"]
                for n in range(1, 100001) if n % 10]

    def list_while_exporting():
        begin = monotonic()
        response = session.get("/api/certificates", params=params)
        end = monotonic()
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == len(expected)
        assert [row["serial"] for row in data["items"]] == [r[2] for r in expected[:20]]
        return begin, end

    with live_server() as url, httpx.Client(
        base_url=url, headers=ALICE, timeout=60, trust_env=False
    ) as session, ThreadPoolExecutor(max_workers=1) as pool:
        for run in (1, 2):
            start = monotonic()
            with session.stream("GET", EXPORT, params=params) as response:
                response.raise_for_status()
                chunks = response.iter_bytes()
                first = next(chunks)
                if run == 1:
                    listing = pool.submit(list_while_exporting)
                payload = first + b"".join(chunks)
            finish = monotonic()
            if run == 1:
                begin, end = listing.result()
                print(f"list 200 at +{begin-start:.4f}..{end-start:.4f}s, export +0..{finish-start:.4f}s")
                assert start < begin < end < finish
            assert finish - start <= 60
            reader = csv.reader(io.StringIO(payload.decode("utf-8")))
            assert next(reader) == HEADER
            for n, (actual, oracle) in enumerate(zip(reader, expected, strict=True), 1):
                assert actual == oracle, f"第 {n} 行不一致"
            print(f"export {run}: {finish-start:.4f}s, {len(payload)} bytes, {len(expected)} rows, 0 mismatches")

        # Change only the throwaway large DB after the original A6 assertions.
        verify_full_multiday_exports(session)


def verify_full_multiday_exports(session):
    days = ["2026-01-09", "2026-01-11", "2026-01-12"]
    with db.transaction() as conn:
        for bucket, utc in [(0, "2026-01-09T12:30:00Z"), (2, "2026-01-11T13:30:00Z")]:
            conn.execute(
                """UPDATE certificates SET issued_at=?,issue_date=?
                   WHERE tenant_id=1 AND CAST(substr(serial,3) AS INTEGER)%3=?""",
                (utc, days[bucket], bucket),
            )
    for order in ("asc", "desc"):
        # Stable sort starts in ID order. No SQL or implementation helpers in the oracle.
        numbers = sorted(range(1, 100001), key=lambda n: n % 3, reverse=order == "desc")
        params = {"sort": "issue_date", "order": order}
        for run in (1, 2):
            start = monotonic()
            response = session.get(EXPORT, params=params)
            duration = monotonic() - start
            assert response.status_code == 200 and duration <= 60
            reader = csv.reader(io.StringIO(response.text))
            assert next(reader) == HEADER
            for actual, n in zip(reader, numbers, strict=True):
                assert actual == ["Alex Lee" if n % 10 else "Other Learner",
                                  "Safety 101", f"E-{n:06d}", days[n % 3]]
            print(f"full {order} {run}: {duration:.4f}s, {len(response.content)} bytes, "
                  "100000 rows, 3 dates, 0 mismatches")

    start = monotonic()
    response = session.get(EXPORT, params={"course_id": 1})
    duration = monotonic() - start
    assert response.status_code == 200 and duration <= 60
    reader = csv.DictReader(io.StringIO(response.text))
    assert [r["serial"] for r in reader] == [f"E-{n:06d}" for n in numbers]
    print(f"course 1: {duration:.4f}s, 100000 latest rows, 0 serial mismatches")
