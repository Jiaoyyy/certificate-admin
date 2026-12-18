import csv
import io

import pytest

from backend import db

ALICE = {"X-Actor": "alice@east.test"}
BOB = {"X-Actor": "bob@west.test"}
LIST = "/api/certificates"


def test_a1_read_boundaries(client):
    for path in ("/api/courses", LIST, LIST + "/export", LIST + "/1"):
        assert client.get(path).status_code == 401
        assert client.get(path, headers={"X-Actor": "ghost"}).status_code == 401
        assert client.get(path, headers=BOB, params={"tenant_id": 1}).status_code == 422
    assert client.get("/api/courses", headers=BOB).json() == [
        {"id": 2, "title": "Safety 101", "completed_count": 2, "total_count": 3}
    ]
    data = client.get(LIST, headers=BOB, params={"q": "  alex LEE "}).json()
    assert data["total"] == 1 and data["items"][0]["serial"] == "W-000001"
    assert client.get(LIST, headers=BOB, params={"q": "E-000001"}).json()["total"] == 0
    forbidden = client.get(LIST + "/1", headers=BOB)
    missing = client.get(LIST + "/999", headers=BOB)
    assert forbidden.status_code == missing.status_code == 404
    assert forbidden.json() == missing.json()
    exported = client.get(LIST + "/export", headers=BOB, params={"q": "Alex Lee"})
    assert "W-000001" in exported.text and "E-000001" not in exported.text


@pytest.mark.parametrize("query", ["sort=unknown", "order=x", "page=0", "page_size=101"])
def test_invalid(client, query):
    assert client.get(f"{LIST}?{query}", headers=ALICE).status_code == 422
    assert client.get(f"{LIST}/export?{query}", headers=ALICE).status_code == 422


def test_search_by_serial_and_literal_metacharacters(client):
    assert client.get(LIST, headers=ALICE, params={"q": "e-000"}).json()["total"] == 1
    for term in ("%", "_", "!", "' OR 1=1"):
        assert client.get(LIST, headers=ALICE, params={"q": term}).json()["total"] == 0


def test_a5_local_clock(client):
    for headers, expected in ((ALICE, "2026-01-11 00:30"), (BOB, "2026-01-10 21:30")):
        item = client.get(LIST, headers=headers).json()["items"][0]
        assert item["issued_at"] == "2026-01-10T13:30:00Z"
        assert item["issue_local"] == expected and item["issue_date"] == expected[:10]
        assert client.get(f"{LIST}/{item['id']}", headers=headers).json() == item
        rows = list(csv.reader(io.StringIO(client.get(LIST + "/export", headers=headers).text)))
        assert rows[1] == ["Alex Lee", "Safety 101", item["serial"], expected[:10]]


def test_a5_local_day_order_across_pages(client):
    with db.transaction() as conn:
        conn.executemany(
            """INSERT INTO certificates
               (id,tenant_id,course_id,learner_id,serial,issued_at,issue_date,status)
               VALUES (?,1,1,?,?,?,?,'valid')""",
            [(3, 3, "Z", "2026-01-10T13:15:00Z", "2026-01-11"),
             (4, 4, "A", "2026-01-10T12:59:00Z", "2026-01-10")],
        )
    for sort, order, expected in (
        ("issue_date", "asc", [4, 1, 3]),
        ("issue_date", "desc", [1, 3, 4]),
        ("learner_name", "asc", [1, 4, 3]),
        ("serial", "desc", [3, 1, 4]),
        ("course_title", "desc", [1, 3, 4]),
    ):
        params = {"sort": sort, "order": order}
        items = []
        for page in range(1, 5):
            data = client.get(LIST, headers=ALICE, params={**params, "page": page, "page_size": 1}).json()
            assert data["total"] == 3 and data["page"] == page
            items.extend(data["items"])
        assert [i["id"] for i in items] == expected
        rows = client.get(LIST + "/export", headers=ALICE, params=params)
        assert [r["serial"] for r in csv.DictReader(io.StringIO(rows.text))] == [
            i["serial"] for i in items
        ]


def test_course_latest_before_search_pagination_and_export(client):
    with db.transaction() as conn:
        conn.execute("UPDATE learners SET name='Alex Lee' WHERE id=3")
        conn.execute("UPDATE certificates SET status='revoked' WHERE id=1")
        # Latest for learner 1 has a smaller ID, for learner 3 the times tie.
        conn.executemany(
            """INSERT INTO certificates
               (id,tenant_id,course_id,learner_id,serial,issued_at,issue_date,status)
               VALUES (?,1,?,?,?,?,'2026-01-11',?)""",
            [(3, 1, 1, "latest-A", "2026-01-10T15:00:00Z", "revoked"),
             (4, 1, 1, "old-A", "2026-01-10T14:00:00Z", "revoked"),
             (5, 1, 3, "old-B", "2026-01-10T14:30:00Z", "revoked"),
             (6, 1, 3, "latest-B", "2026-01-10T14:30:00Z", "valid"),
             (7, 3, 3, "other-course", "2026-01-10T15:30:00Z", "valid")],
        )
    for path in (LIST, LIST + "/export"):
        forbidden = client.get(path, headers=ALICE, params={"course_id": 2})
        missing = client.get(path, headers=ALICE, params={"course_id": 999})
        assert forbidden.status_code == missing.status_code == 404
        assert forbidden.json() == missing.json()
    params = {"course_id": 1, "q": "Alex Lee", "sort": "serial", "order": "asc"}
    for page, serial, status in [(1, "latest-A", "revoked"), (2, "latest-B", "valid")]:
        data = client.get(LIST, headers=ALICE, params={**params, "page": page, "page_size": 1}).json()
        assert data["total"] == 2
        assert [(i["serial"], i["status"]) for i in data["items"]] == [(serial, status)]
    for query, expected in [(params, ["latest-A", "latest-B"]),
                            ({"course_id": 1, "q": "old"}, []),
                            ({"course_id": 3}, ["other-course"]),
                            ({"q": "old"}, ["old-A", "old-B"])]:
        result = client.get(LIST, headers=ALICE, params=query).json()
        assert [item["serial"] for item in result["items"]] == expected
        export = client.get(LIST + "/export", headers=ALICE, params=query)
        assert [r["serial"] for r in csv.DictReader(io.StringIO(export.text))] == expected
    assert client.get(LIST, headers=ALICE).json()["total"] == 6
    assert client.get(LIST + "/4", headers=ALICE).json()["serial"] == "old-A"


def test_sydney_dst_boundaries(client):
    # Independent Sydney wall-clock examples, including each local midnight.
    cases = [
        ("2026-10-03T16:00:00Z", "2026-10-04 03:00"),
        ("2026-04-04T16:00:00Z", "2026-04-05 02:00"),
        ("2026-04-04T12:59:00Z", "2026-04-04 23:59"),
        ("2026-10-03T13:59:00Z", "2026-10-03 23:59"),
        ("2026-04-04T13:00:00Z", "2026-04-05 00:00"),
        ("2026-10-03T14:00:00Z", "2026-10-04 00:00"),
        ("2026-04-04T15:59:00Z", "2026-04-05 02:59"),
        ("2026-10-03T15:59:00Z", "2026-10-04 01:59"),
    ]
    with db.transaction() as conn:
        for i, (utc, local) in enumerate(cases, 100):
            day = db.issue_date(utc, "Australia/Sydney")
            assert day == local[:10]
            conn.execute("INSERT INTO learners VALUES (?,1,'DST')", (i,))
            conn.execute("INSERT INTO enrollments VALUES (1,1,?,1)", (i,))
            conn.execute(
                """INSERT INTO certificates
                   (id,tenant_id,course_id,learner_id,serial,issued_at,issue_date,status)
                   VALUES (?,1,1,?,?,?,?,'valid')""", (i, i, f"DST-{i}", utc, day)
            )
    for order in ("asc", "desc"):
        params = {"q": "DST", "sort": "issue_date", "order": order}
        oracle = sorted(enumerate(cases, 100), key=lambda pair: pair[1][1][:10],
                        reverse=order == "desc")
        items = client.get(LIST, headers=ALICE, params=params).json()["items"]
        assert [(i["id"], i["issue_local"]) for i in items] == [
            (idx, local) for idx, (_, local) in oracle
        ]
        response = client.get(LIST + "/export", headers=ALICE, params=params)
        assert [(r["serial"], r["issue_date"]) for r in csv.DictReader(io.StringIO(response.text))] == [
            (f"DST-{idx}", local[:10]) for idx, (_, local) in oracle
        ]
