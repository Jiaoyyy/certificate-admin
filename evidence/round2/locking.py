"""Run against a checkout selected by PYTHONPATH. All DB files are temporary."""
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch
from contextlib import closing

from fastapi.testclient import TestClient
from backend import db, write
from backend.main import app

headers = {"X-Actor": "alice@east.test", "Idempotency-Key": "round2"}
url = "/api/courses/1/issue"


def send(client, body):
    start = time.monotonic()
    response = client.post(url, json=body)
    return response, round(time.monotonic() - start, 4)


def counts():
    with closing(db.connect()) as conn:
        return tuple(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                     for table in ("operations", "certificates", "audit"))


def run():
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["DB_PATH"] = tmp + "/committed.sqlite"
        with TestClient(app, headers=headers) as client:
            original, _ = send(client, {})
            assert original.status_code == 200
            before = counts()
            with db.transaction(), ThreadPoolExecutor(2) as pool:
                replay, conflict = pool.map(lambda body: send(client, body), [{}, {"note":"different"}])
                print("committed replay", replay[0].status_code, replay[1],
                      "seconds, conflict", conflict[0].status_code, conflict[1],
                      "seconds, identical", original.json() == replay[0].json(), flush=True)
            assert before == counts() == (1, 4, 4)

        os.environ["DB_PATH"] = tmp + "/inflight.sqlite"
        entered = Event()
        release = Event()
        real = write.issue_one

        def slow(*args):
            entered.set()
            assert release.wait(20)
            return real(*args)

        with TestClient(app, headers=headers) as client, patch.object(write, "issue_one", slow), ThreadPoolExecutor(2) as pool:
            first = pool.submit(send, client, {})
            assert entered.wait(5)
            second = pool.submit(send, client, {})
            time.sleep(6.5)  # past the real SQLite busy timeout, before commit
            print("second completed before commit", second.done(), "visible counts", counts())
            release.set()
            a, b = first.result(), second.result()
            retry, _ = send(client, {})
            print("uncommitted first", a[0].status_code, a[1], "second", b[0].status_code, b[1],
                  "identical", a[0].json() == b[0].json(), "later replay identical", a[0].json() == retry.json(),
                  "final operations, certificates, audit", counts())
            assert counts() == (1, 4, 4)
            assert a[0].json() == retry.json()


if __name__ == "__main__":
    run()
