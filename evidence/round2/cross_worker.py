"""Separate process holds the same operation uncommitted beyond busy_timeout."""
from multiprocessing import get_context
from tempfile import TemporaryDirectory
from contextlib import closing
from unittest.mock import patch
import time
from threading import Timer
import os
from fastapi.testclient import TestClient
from backend import db, write
from backend.main import app

headers = {"X-Actor": "alice@east.test", "Idempotency-Key": "slow-shared"}
url = "/api/courses/1/issue"


def writer(start, release, queue):
    original = write.issue_one

    def hold(*args):
        start.set()
        assert release.wait(20)
        return original(*args)

    with TestClient(app, headers=headers) as client, patch.object(write, "issue_one", hold):
        queue.put(client.post(url, json={}).raise_for_status().json())


if __name__ == "__main__":
    ctx = get_context("spawn")
    start, release, queue = ctx.Event(), ctx.Event(), ctx.Queue()
    with TemporaryDirectory() as tmp:
        os.environ["DB_PATH"] = tmp + "/cross.sqlite"
        with TestClient(app, headers=headers) as client:
            worker = ctx.Process(target=writer, args=(start, release, queue))
            worker.start()
            try:
                assert start.wait(10)
                timer = Timer(6.5, release.set)
                timer.start()
                t = time.monotonic()
                reply = client.post(url, json={})
                print("Separate worker, first uncommitted, duplicate", reply.status_code,
                      "elapsed", round(time.monotonic()-t, 4))
                timer.join()
            finally:
                release.set()
                worker.join(10)
            assert worker.exitcode == 0
            original = queue.get(timeout=2)
            retry = client.post(url, json={})
            assert retry.json() == original
            print("Later retry identical", retry.status_code)
            with closing(db.connect()) as conn:
                print("Final operations, certificates, audits", [conn.execute(
                    f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    for table in ("operations", "certificates", "audit")])
