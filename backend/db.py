"""SQLite connection, schema and tenant-bound actor resolution."""
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import Header, HTTPException

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "data" / "demo.sqlite"


def connect() -> sqlite3.Connection:
    path = Path(os.environ.get("DB_PATH", DEFAULT_PATH))
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def transaction():
    with closing(connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        yield conn


def actor(x_actor: Annotated[str | None, Header()] = None) -> sqlite3.Row:
    with closing(connect()) as conn:
        admin = conn.execute(
            """SELECT a.id, a.tenant_id, a.email, t.tz
               FROM admins a JOIN tenants t ON t.id=a.tenant_id WHERE a.email=?""",
            (x_actor,),
        ).fetchone()
    if admin is None:
        raise HTTPException(401, "管理员身份无效")
    return admin


def issue_date(issued_at: str, tz: str) -> str:
    return datetime.fromisoformat(issued_at).astimezone(ZoneInfo(tz)).date().isoformat()


CERTIFICATES = """
    CREATE TABLE IF NOT EXISTS certificates (
        id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL,
        course_id INTEGER NOT NULL, learner_id INTEGER NOT NULL,
        serial TEXT NOT NULL UNIQUE, issued_at TEXT NOT NULL, issue_date TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('valid','revoked')),
        UNIQUE(tenant_id,id),
        FOREIGN KEY(tenant_id,course_id,learner_id)
            REFERENCES enrollments(tenant_id,course_id,learner_id)
    )
"""


def ensure_certificates(conn):
    # Legacy table-level UNIQUE constraints cannot be dropped with DROP INDEX.
    legacy = any(
        [col["name"] for col in conn.execute("SELECT name FROM pragma_index_info(?) ORDER BY seqno",
                                               (idx["name"],))]
        == ["tenant_id", "course_id", "learner_id"]
        for idx in conn.execute("PRAGMA index_list(certificates)")
        if idx["unique"] and not idx["partial"]
    )
    if legacy:
        conn.execute(CERTIFICATES.replace("IF NOT EXISTS certificates", "certificates_new"))
        conn.execute("""INSERT INTO certificates_new
                        SELECT id,tenant_id,course_id,learner_id,serial,issued_at,issue_date,status
                        FROM certificates""")
        conn.execute("DROP TABLE certificates")
        conn.execute("ALTER TABLE certificates_new RENAME TO certificates")
    else:
        conn.execute(CERTIFICATES)
    conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS certificate_valid
                    ON certificates(tenant_id,course_id,learner_id) WHERE status='valid'""")
    conn.execute("CREATE INDEX IF NOT EXISTS certificate_date ON certificates(tenant_id,issue_date,id)")
    conn.execute("CREATE INDEX IF NOT EXISTS certificate_serial ON certificates(tenant_id,serial)")
    if legacy and conn.execute("PRAGMA foreign_key_check").fetchone():
        raise sqlite3.IntegrityError("迁移后外键检查失败")


def init_db():
    with closing(connect()) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        # Only this private schema connection disables FK enforcement, allowing
        # replacement of the audit parent. Any failure closes it without commit.
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS tenants (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, tz TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS admins (
            id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL REFERENCES tenants(id),
            email TEXT NOT NULL UNIQUE, UNIQUE(tenant_id,id)
        );
        CREATE TABLE IF NOT EXISTS courses (
            id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL REFERENCES tenants(id),
            title TEXT NOT NULL, UNIQUE(tenant_id,id)
        );
        CREATE TABLE IF NOT EXISTS learners (
            id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL REFERENCES tenants(id),
            name TEXT NOT NULL, UNIQUE(tenant_id,id)
        );
        CREATE TABLE IF NOT EXISTS enrollments (
            tenant_id INTEGER NOT NULL, course_id INTEGER NOT NULL, learner_id INTEGER NOT NULL,
            completed INTEGER NOT NULL CHECK(completed IN (0,1)),
            PRIMARY KEY(tenant_id,course_id,learner_id),
            FOREIGN KEY(tenant_id,course_id) REFERENCES courses(tenant_id,id),
            FOREIGN KEY(tenant_id,learner_id) REFERENCES learners(tenant_id,id)
        );
        CREATE TABLE IF NOT EXISTS operations (
            id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL, actor_id INTEGER NOT NULL,
            key TEXT NOT NULL, fingerprint TEXT NOT NULL, result_json TEXT NOT NULL,
            UNIQUE(tenant_id,actor_id,key),
            FOREIGN KEY(tenant_id,actor_id) REFERENCES admins(tenant_id,id)
        );
        CREATE TABLE IF NOT EXISTS audit (
            id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL, actor_id INTEGER NOT NULL,
            certificate_id INTEGER NOT NULL, action TEXT NOT NULL CHECK(action IN ('issued','revoked')),
            at TEXT NOT NULL, UNIQUE(tenant_id,certificate_id,action),
            FOREIGN KEY(tenant_id,actor_id) REFERENCES admins(tenant_id,id),
            FOREIGN KEY(tenant_id,certificate_id) REFERENCES certificates(tenant_id,id)
        );
        """)
        ensure_certificates(conn)
        conn.commit()
