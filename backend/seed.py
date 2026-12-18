"""Seed once, or generate an isolated 100,000-certificate East database."""
import argparse
import os
from pathlib import Path

from . import db

ISSUED_AT = "2026-01-10T13:30:00Z"
TENANTS = [(1, "East", "Australia/Sydney"), (2, "West", "Australia/Perth")]


def seed(*, large=False):
    with db.transaction() as conn:
        if conn.execute("SELECT 1 FROM tenants LIMIT 1").fetchone():
            return
        conn.executemany("INSERT INTO tenants VALUES (?,?,?)", TENANTS)
        conn.executemany("INSERT INTO admins VALUES (?,?,?)", [
            (1, 1, "alice@east.test"), (2, 2, "bob@west.test"),
        ])
        conn.executemany("INSERT INTO courses VALUES (?,?,?)", [
            (1, 1, "Safety 101"), (2, 2, "Safety 101"), (3, 1, "First Aid"),
        ])
        conn.executemany("INSERT INTO learners VALUES (?,?,?)", [
            (1, 1, "Alex Lee"), (2, 2, "Alex Lee"),
            (3, 1, "Mia Chen"), (4, 1, "Amir Ali"), (5, 1, "Ella Clark"),
            (6, 2, "Jay Singh"), (7, 2, "Riley Jones"),
        ])
        conn.executemany("INSERT INTO enrollments VALUES (?,?,?,?)", [
            (1, 1, 1, 1), (1, 1, 3, 1), (1, 1, 4, 1), (1, 1, 5, 0),
            (2, 2, 2, 1), (2, 2, 6, 1), (2, 2, 7, 0), (1, 3, 3, 1),
        ])
        dates = {t: db.issue_date(ISSUED_AT, tz) for t, _, tz in TENANTS}
        conn.executemany(
            """INSERT INTO certificates
               (id,tenant_id,course_id,learner_id,serial,issued_at,issue_date,status)
               VALUES (?,?,?,?,?,?,?,'valid')""",
            [(1, 1, 1, 1, "E-000001", ISSUED_AT, dates[1]),
             (2, 2, 2, 2, "W-000001", ISSUED_AT, dates[2])],
        )
        if large:
            # Serial E-n is an Alex Lee match unless n is divisible by ten.
            numbers = range(2, 100_001)
            conn.executemany("INSERT INTO learners VALUES (?,1,?)", (
                (100 + n, "Alex Lee" if n % 10 else "Other Learner") for n in numbers
            ))
            conn.executemany("INSERT INTO enrollments VALUES (1,1,?,1)", (
                (100 + n,) for n in numbers
            ))
            conn.executemany(
                """INSERT INTO certificates
                   (id,tenant_id,course_id,learner_id,serial,issued_at,issue_date,status)
                   VALUES (?,1,1,?,?,?,?,'valid')""",
                ((n + 1, 100 + n, f"E-{n:06d}", ISSUED_AT, dates[1]) for n in numbers),
            )
        conn.execute("""INSERT INTO audit(tenant_id,actor_id,certificate_id,action,at)
                        SELECT c.tenant_id,a.id,c.id,'issued',c.issued_at
                        FROM certificates c JOIN admins a ON a.tenant_id=c.tenant_id""")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--large", action="store_true", required=True)
    parser.add_argument("--db", required=True, type=Path)
    path = parser.parse_args().db.resolve()
    if path == db.DEFAULT_PATH.resolve():
        parser.error("禁止将大库写入默认演示路径")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.touch(exist_ok=False)
    except FileExistsError:
        parser.error("目标文件已存在，请指定新路径")
    os.environ["DB_PATH"] = str(path)
    db.init_db()
    seed(large=True)
    print(f"{path} | East: 100000 | East q=Lee: 90000 | West: 1")


if __name__ == "__main__":
    main()
