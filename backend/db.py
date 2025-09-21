import os
import asyncio
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional
import logging

from dotenv import load_dotenv

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

# Load .env from repository root then backend folder (backend .env can override)
root_env = Path(__file__).resolve().parent.parent / ".env"
backend_env = Path(__file__).resolve().parent / ".env"
if root_env.exists():
    load_dotenv(dotenv_path=root_env)
if backend_env.exists():
    load_dotenv(dotenv_path=backend_env)

# Configuration
MONGODB_URI = os.getenv("MONGODB_URI")
DB_NAME = os.getenv("DB_NAME", "campus_db")
DB_DRIVER = os.getenv("DB_DRIVER", "mongodb").lower()  # 'mongodb' or 'sqlite'
SQLITE_PATH = os.getenv("SQLITE_PATH", str(Path(__file__).resolve().parent.parent / "_data.sqlite"))

logger.info("DB_DRIVER: %s", DB_DRIVER)
logger.info("DB_NAME: %s", DB_NAME)
logger.info("MONGODB_URI: %s", "<redacted>" if MONGODB_URI else "<not set>")


def normalize_doc(doc: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not doc:
        return None
    out = dict(doc)
    # try to stringify ObjectId-like _id
    if "_id" in out:
        try:
            out["_id"] = str(out["_id"])
        except Exception:
            pass
    return out


# Default placeholders (will be assigned below)
students = None
conversations = None
notifications = None
users = None


# -------------------- SQLite adapter --------------------
class SQLiteCollection:
    def __init__(self, db_path: str, table: str):
        self.db_path = db_path
        self.table = table
        self._conn = None
        self._inited = False

    async def _connect(self):
        if self._conn is None:
            import aiosqlite

            self._conn = await aiosqlite.connect(self.db_path)
            # return rows as tuples; we'll map manually
        if not self._inited:
            await self._ensure_tables()
            self._inited = True

    async def _ensure_tables(self):
        # create minimal tables used by the app
        await self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id TEXT UNIQUE,
                name TEXT,
                department TEXT,
                email TEXT,
                created_at TEXT,
                last_active TEXT
            )
            """
        )
        await self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                role TEXT,
                content TEXT,
                ts TEXT
            )
            """
        )
        await self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id TEXT,
                message TEXT,
                sent_at TEXT
            )
            """
        )
        await self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE,
                password_hash TEXT,
                name TEXT,
                created_at TEXT
            )
            """
        )
        await self._conn.commit()

    async def insert_one(self, doc: Dict[str, Any]):
        await self._connect()
        if self.table == "students":
            await self._conn.execute(
                "INSERT OR REPLACE INTO students (student_id, name, department, email, created_at, last_active) VALUES (?, ?, ?, ?, ?, ?)",
                (doc.get("student_id"), doc.get("name"), doc.get("department"), doc.get("email"), str(doc.get("created_at")), str(doc.get("last_active"))),
            )
            await self._conn.commit()
            cur = await self._conn.execute("SELECT student_id FROM students WHERE student_id=?", (doc.get("student_id"),))
            row = await cur.fetchone()
            class R: pass
            r = R()
            r.inserted_id = row[0] if row else None
            return r

        if self.table == "conversations":
            await self._conn.execute(
                "INSERT INTO conversations (session_id, role, content, ts) VALUES (?, ?, ?, ?)",
                (doc.get("session_id"), doc.get("role"), doc.get("content"), str(doc.get("ts"))),
            )
            await self._conn.commit()
            cur = await self._conn.execute("SELECT last_insert_rowid()")
            row = await cur.fetchone()
            class R: pass
            r = R(); r.inserted_id = row[0]
            return r

        if self.table == "notifications":
            await self._conn.execute(
                "INSERT INTO notifications (student_id, message, sent_at) VALUES (?, ?, ?)",
                (doc.get("student_id"), doc.get("message"), str(doc.get("sent_at"))),
            )
            await self._conn.commit()
            cur = await self._conn.execute("SELECT last_insert_rowid()")
            row = await cur.fetchone()
            class R: pass
            r = R(); r.inserted_id = row[0]
            return r

        if self.table == "users":
            await self._conn.execute(
                "INSERT OR REPLACE INTO users (email, password_hash, name, created_at) VALUES (?, ?, ?, ?)",
                (doc.get("email"), doc.get("password_hash"), doc.get("name"), str(doc.get("created_at"))),
            )
            await self._conn.commit()
            cur = await self._conn.execute("SELECT email FROM users WHERE email=?", (doc.get("email"),))
            row = await cur.fetchone()
            class R: pass
            r = R(); r.inserted_id = row[0] if row else None
            return r

    async def find_one(self, filt: Dict[str, Any]):
        await self._connect()
        if self.table == "students":
            sid = filt.get("student_id")
            cur = await self._conn.execute(
                "SELECT student_id, name, department, email, created_at, last_active FROM students WHERE student_id=?",
                (sid,),
            )
            row = await cur.fetchone()
            if not row:
                return None
            return {"student_id": row[0], "name": row[1], "department": row[2], "email": row[3], "created_at": row[4], "last_active": row[5]}
        if self.table == "conversations":
            session_id = filt.get("session_id")
            cur = await self._conn.execute(
                "SELECT session_id, role, content, ts FROM conversations WHERE session_id=? ORDER BY ts DESC LIMIT 1",
                (session_id,),
            )
            row = await cur.fetchone()
            if not row:
                return None
            return {"session_id": row[0], "role": row[1], "content": row[2], "ts": row[3]}
        if self.table == "users":
            email = filt.get("email")
            cur = await self._conn.execute(
                "SELECT email, password_hash, name, created_at FROM users WHERE email=?",
                (email,),
            )
            row = await cur.fetchone()
            if not row:
                return None
            return {"email": row[0], "password_hash": row[1], "name": row[2], "created_at": row[3]}
        return None

    async def update_one(self, filt: Dict[str, Any], update: Dict[str, Any]):
        await self._connect()
        if self.table != "students":
            class R: pass
            r = R(); r.matched_count = 0
            return r
        sid = filt.get("student_id")
        changes = update.get("$set", {})
        for k, v in changes.items():
            if k in ("name", "department", "email", "last_active"):
                await self._conn.execute(f"UPDATE students SET {k}=? WHERE student_id=?", (str(v), sid))
        await self._conn.commit()
        class R: pass
        r = R(); r.matched_count = 1
        return r

    async def delete_one(self, filt: Dict[str, Any]):
        await self._connect()
        if self.table != "students":
            class R: pass
            r = R(); r.deleted_count = 0
            return r
        sid = filt.get("student_id")
        cur = await self._conn.execute("DELETE FROM students WHERE student_id=?", (sid,))
        await self._conn.commit()
        # aiosqlite doesn't provide rowcount reliably; return deleted_count=1 for now if no error
        class R: pass
        r = R(); r.deleted_count = 1
        return r

    async def delete_many(self, filt: Dict[str, Any]):
        """Minimal delete_many for conversations by session_id."""
        await self._connect()
        class R: pass
        r = R(); r.deleted_count = 0
        if self.table == "conversations":
            session_id = filt.get("session_id")
            if session_id is None:
                return r
            await self._conn.execute("DELETE FROM conversations WHERE session_id=?", (session_id,))
            await self._conn.commit()
            r.deleted_count = 1  # we don't know exact count; signal success
        return r

    async def find(self, filt: Optional[Dict[str, Any]] = None):
        await self._connect()

        class _Cursor:
            def __init__(self, outer: "SQLiteCollection", filt: Optional[Dict[str, Any]]):
                self.outer = outer
                self.filt = filt or {}
                self._sort_field = None
                self._sort_dir = -1  # default desc
                self._limit = None

            def sort(self, field: str, direction: int):
                self._sort_field = field
                self._sort_dir = direction
                return self

            def limit(self, n: int):
                self._limit = int(n)
                return self

            def __aiter__(self):
                self._iter = self._gen()
                return self

            async def __anext__(self):
                try:
                    return await self._iter.__anext__()
                except StopAsyncIteration:
                    raise

            async def _gen(self):
                # Build SQL based on table, filter, sort, limit
                if self.outer.table == "students":
                    where = ""
                    params: List[Any] = []
                    # support filtering by student_id
                    if "student_id" in self.filt:
                        where = "WHERE student_id=?"
                        params.append(self.filt["student_id"])
                    order_field = "created_at" if self._sort_field in (None, "created_at") else self._sort_field
                    order_dir = "DESC" if (self._sort_dir is None or self._sort_dir < 0) else "ASC"
                    limit_sql = f" LIMIT {self._limit}" if self._limit else ""
                    sql = f"SELECT student_id, name, department, email, created_at, last_active FROM students {where} ORDER BY {order_field} {order_dir}{limit_sql}"
                    cur = await self.outer._conn.execute(sql, params)
                    rows = await cur.fetchall()
                    for row in rows:
                        yield {"student_id": row[0], "name": row[1], "department": row[2], "email": row[3], "created_at": row[4], "last_active": row[5]}
                elif self.outer.table == "conversations":
                    where = ""
                    params = []
                    if "session_id" in self.filt:
                        where = "WHERE session_id=?"
                        params.append(self.filt["session_id"])
                    order_field = "ts" if self._sort_field in (None, "ts") else self._sort_field
                    order_dir = "DESC" if (self._sort_dir is None or self._sort_dir < 0) else "ASC"
                    limit_sql = f" LIMIT {self._limit}" if self._limit else ""
                    sql = f"SELECT session_id, role, content, ts FROM conversations {where} ORDER BY {order_field} {order_dir}{limit_sql}"
                    cur = await self.outer._conn.execute(sql, params)
                    rows = await cur.fetchall()
                    for row in rows:
                        yield {"session_id": row[0], "role": row[1], "content": row[2], "ts": row[3]}

        return _Cursor(self, filt)

    async def aggregate(self, pipeline: List[Dict[str, Any]]):
        """Minimal aggregate support for group-by department used by analytics."""
        await self._connect()
        # support simple pipeline: group by department, count, sort by count desc
        # find GROUP stage
        for stage in pipeline:
            if "$group" in stage:
                if stage["$group"].get("_id") == "$department":
                    cur = await self._conn.execute("SELECT department, COUNT(*) as cnt FROM students GROUP BY department ORDER BY cnt DESC")
                    rows = await cur.fetchall()
                    for r in rows:
                        yield {"_id": r[0], "count": r[1]}
                    return
        # fallback: no-op
        return

    async def count_documents(self, filt: Dict[str, Any]):
        await self._connect()
        if self.table != "students":
            return 0
        if not filt:
            cur = await self._conn.execute("SELECT COUNT(*) FROM students")
            row = await cur.fetchone()
            return row[0]
        # simple handling for last_active >= since (ISO string)
        if "last_active" in filt:
            cond = filt["last_active"]
            # assume cond is {'$gte': iso_string}
            if isinstance(cond, dict) and "$gte" in cond:
                since = str(cond["$gte"])
                cur = await self._conn.execute("SELECT COUNT(*) FROM students WHERE last_active>=?", (since,))
                row = await cur.fetchone()
                return row[0]
        return 0


# -------------------- MongoDB (Motor) setup --------------------
if DB_DRIVER == "mongodb" and MONGODB_URI:
    try:
        from motor.motor_asyncio import AsyncIOMotorClient

        _client = AsyncIOMotorClient(MONGODB_URI)
        _db = _client[DB_NAME]
        students = _db.students
        conversations = _db.conversations
        notifications = _db.notifications
        users = _db.users
        # NOTE: Do not create unique index automatically here because an existing
        # duplicate in the collection may cause index build failures at import time.
        # Uniqueness is enforced at the application level in tools.add_student.
    except Exception:
        logger.exception("Failed to initialize Motor client; falling back to sqlite")
        DB_DRIVER = "sqlite"


# -------------------- SQLite setup fallback --------------------
if DB_DRIVER == "sqlite" or (DB_DRIVER == "mongodb" and not MONGODB_URI):
    # create collection wrappers
    students = SQLiteCollection(SQLITE_PATH, "students")
    conversations = SQLiteCollection(SQLITE_PATH, "conversations")
    notifications = SQLiteCollection(SQLITE_PATH, "notifications")
    users = SQLiteCollection(SQLITE_PATH, "users")


__all__ = ["students", "conversations", "notifications", "users", "normalize_doc"]
