import json
from fastapi import FastAPI, HTTPException, Depends, Header
from fastapi.responses import StreamingResponse
from dotenv import load_dotenv
from fastapi.middleware.cors import CORSMiddleware

load_dotenv()

from backend import tools, agent
from backend.models import StudentCreate, StudentUpdate, ChatRequest, NotifyEmailRequest
from backend import cli_agent
from threading import Thread
import asyncio
from backend import db
from datetime import datetime
import uuid
import os
from jose import jwt, JWTError
from passlib.context import CryptContext
from pydantic import BaseModel, EmailStr

# -------------------- Auth setup --------------------
SECRET_KEY = os.getenv("JWT_SECRET", os.getenv("SECRET_KEY", "dev-secret-change-me"))
ALGORITHM = os.getenv("JWT_ALGO", "HS256")
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("JWT_EXPIRE_MINUTES", "1440"))  # default 24h

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserIn(BaseModel):
    email: EmailStr
    password: str
    name: str | None = None


def verify_password(plain_password: str, password_hash: str) -> bool:
    try:
        return pwd_context.verify(plain_password, password_hash)
    except Exception:
        return False


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


async def authenticate_user(email: str, password: str):
    u = await db.users.find_one({"email": email})
    if not u:
        return None
    if not verify_password(password, u.get("password_hash") or ""):
        return None
    return u


def create_access_token(data: dict, expires_minutes: int = ACCESS_TOKEN_EXPIRE_MINUTES) -> str:
    to_encode = data.copy()
    # simple exp as minutes since epoch handled by clients is optional; we omit for simplicity
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


async def get_current_user(authorization: str | None = Header(default=None)):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Not authenticated")
    token = authorization.split(" ", 1)[1]
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        email: str = payload.get("sub")
        if email is None:
            raise HTTPException(status_code=401, detail="Invalid token")
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid token")
    user = await db.users.find_one({"email": email})
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return user

app = FastAPI(title="Campus Admin Agent")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.on_event("startup")
async def start_cli_thread():
    """Spawn a background thread that reads terminal input and forwards to the CLI agent.

    This lets you run: uvicorn backend.main:app --reload --port 8000
    and also type commands directly into the same terminal (agent> ...).
    """
    loop = asyncio.get_event_loop()

    def _cli_loop(loop):
        print("CLI agent ready — type commands (add/update/delete/get/list). Ctrl-C to exit.")
        while True:
            try:
                cmd = input("agent> ")
            except EOFError:
                break
            if not cmd:
                continue
            if cmd.strip().lower() in ("exit", "quit", "q"):
                print("Exiting CLI.")
                break
            # schedule the coroutine on the FastAPI event loop
            try:
                future = asyncio.run_coroutine_threadsafe(cli_agent._process_command(cmd, session_id="cli"), loop)
                # wait for result and print it so the CLI behaves like a normal REPL
                try:
                    res = future.result(timeout=60)
                    # print JSON-serializable version
                    try:
                        import json as _json
                        print(_json.dumps(res, default=str, indent=2))
                    except Exception:
                        print(res)
                except Exception as e:
                    print("Command error or timeout:", e)
            except Exception as e:
                print("Failed to schedule command:", e)

    # Gate the CLI thread behind an env flag to avoid stdin issues in some environments
    if os.getenv("ENABLE_CLI", "0").strip().lower() in {"1", "true", "yes"}:
        t = Thread(target=_cli_loop, args=(loop,), daemon=True)
        t.start()


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/")
async def root():
    return {"ok": True, "app": "Campus Admin Agent", "version": 1}


# ---------- Auth ----------
@app.post("/auth/signup", response_model=Token)
async def signup(payload: UserIn):
    existing = await db.users.find_one({"email": payload.email})
    if existing:
        raise HTTPException(status_code=400, detail="User already exists")
    doc = {
        "email": payload.email,
        "password_hash": hash_password(payload.password),
        "name": payload.name or payload.email.split("@")[0].title(),
        "created_at": datetime.utcnow(),
    }
    await db.users.insert_one(doc)
    token = create_access_token({"sub": payload.email})
    return {"access_token": token, "token_type": "bearer"}


@app.post("/auth/login", response_model=Token)
async def login(payload: UserIn):
    u = await authenticate_user(payload.email, payload.password)
    if not u:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    token = create_access_token({"sub": payload["email"] if isinstance(payload, dict) else payload.email})
    return {"access_token": token, "token_type": "bearer"}


# ---------- Chat (non-stream) ----------
@app.post("/chat")
async def chat(body: ChatRequest, user=Depends(get_current_user)):
    gen = await agent.handle_chat(body.session_id or "default", body.message)
    # If generator, collect tokens into a single text
    if hasattr(gen, "__aiter__"):
        text = ""
        async for chunk in gen:
            try:
                payload = chunk.replace("data: ", "").strip()
                obj = json.loads(payload)
                if "token" in obj:
                    text += obj["token"]
            except Exception:
                pass
        # store assistant reply to memory is already handled by agent; return text
        return {"response": text}
    else:
        return {"response": str(gen)}


# ---------- Chat streaming (SSE) ----------
@app.post("/chat/stream")
async def chat_stream(body: ChatRequest, user=Depends(get_current_user)):
    gen = await agent.handle_chat(body.session_id or "default", body.message)
    return StreamingResponse(gen, media_type="text/event-stream")


# ---------- Sessions ----------
@app.get("/sessions")
async def list_sessions(user=Depends(get_current_user)):
    """List recent sessions with last activity timestamp."""
    sessions = {}
    # Iterate recent conversation entries to collect unique sessions (works on Mongo and SQLite adapters)
    cursor = db.conversations.find({}).sort("ts", -1).limit(500)
    async for r in cursor:
        sid = r.get("session_id") or "default"
        ts = r.get("ts")
        if sid not in sessions:
            sessions[sid] = {"session_id": sid, "last_ts": str(ts) if not isinstance(ts, str) else ts, "title": None}

    # Derive a human-friendly title per session: prefer explicit meta title; else first user message
    for sid in list(sessions.keys()):
        # 1) explicit meta title (latest)
        try:
            cur_meta = db.conversations.find({"session_id": sid, "role": "meta"}).sort("ts", -1).limit(1)
            async for m in cur_meta:
                try:
                    import json as _json
                    meta = _json.loads(m.get("content") or "{}")
                    if isinstance(meta, dict) and meta.get("type") == "title" and meta.get("value"):
                        sessions[sid]["title"] = str(meta.get("value"))
                        continue
                except Exception:
                    pass
        except Exception:
            pass
        # 2) earliest user message
        if not sessions[sid]["title"]:
            try:
                cur_first = db.conversations.find({"session_id": sid, "role": "user"}).sort("ts", 1).limit(1)
                async for u in cur_first:
                    text = str(u.get("content") or "").strip()
                    if text:
                        sessions[sid]["title"] = (text[:40] + ("…" if len(text) > 40 else ""))
            except Exception:
                pass
    # Return list sorted by last_ts desc (string safe)
    out = list(sessions.values())
    return out


@app.get("/sessions/{session_id}/messages")
async def get_session_messages(session_id: str, user=Depends(get_current_user)):
    """Fetch all messages for a session ordered by timestamp asc."""
    items = []
    cursor = db.conversations.find({"session_id": session_id or "default"}).sort("ts", 1)
    async for r in cursor:
        items.append({
            "role": r.get("role"),
            "content": r.get("content"),
            "ts": str(r.get("ts"))
        })
    return items


@app.post("/sessions/new")
async def new_session(user=Depends(get_current_user)):
    sid = f"web-{uuid.uuid4().hex[:8]}"
    # Seed a greeting message for convenience
    await db.conversations.insert_one({
        "session_id": sid,
        "role": "assistant",
        "content": "New chat created. How can I help you today?",
        "ts": datetime.utcnow(),
    })
    return {"session_id": sid}


@app.delete("/sessions/{session_id}")
async def delete_session(session_id: str, user=Depends(get_current_user)):
    """Delete all messages for a given session."""
    try:
        # Mongo has delete_many; our SQLite adapter now also implements delete_many for conversations
        res = await db.conversations.delete_many({"session_id": session_id})
        return {"ok": True, "deleted": getattr(res, "deleted_count", 0)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to delete session: {e}")


@app.post("/sessions/{session_id}/title")
async def set_session_title(session_id: str, payload: dict, user=Depends(get_current_user)):
    title = (payload or {}).get("title")
    if not title:
        raise HTTPException(status_code=400, detail="Missing title")
    await db.conversations.insert_one({
        "session_id": session_id or "default",
        "role": "meta",
        "content": json.dumps({"type": "title", "value": str(title)}),
        "ts": datetime.utcnow(),
    })
    return {"ok": True}


# ---------- Students REST ----------
@app.post("/students")
async def create_student(payload: StudentCreate, user=Depends(get_current_user)):
    out = await tools.add_student(payload.name, payload.student_id, payload.department, payload.email)
    return out


@app.get("/students")
async def get_students(user=Depends(get_current_user)):
    return await tools.list_students()


@app.get("/students/{student_id}")
async def get_student(student_id: str, user=Depends(get_current_user)):
    s = await tools.get_student(student_id)
    if not s:
        raise HTTPException(status_code=404, detail="Student not found")
    return s


@app.put("/students/{student_id}")
async def put_student(student_id: str, payload: StudentUpdate, user=Depends(get_current_user)):
    s = await tools.update_student(student_id, payload.field, payload.value)
    if not s:
        raise HTTPException(status_code=404, detail="Student not found")
    return s


@app.delete("/students/{student_id}")
async def remove_student(student_id: str, user=Depends(get_current_user)):
    return await tools.delete_student(student_id)


# ---------- Analytics ----------
@app.get("/analytics")
async def analytics(user=Depends(get_current_user)):
    total = await tools.get_total_students()
    by_dept = await tools.get_students_by_department()
    recent = await tools.get_recent_onboarded_students(limit=10)
    active_last7 = await tools.get_active_students_last_7_days()
    return {
        "total_students": total,
        "by_department": by_dept,
        "recent_onboarded": recent,
        "active_last_7_days": active_last7,
    }


# ---------- FAQs ----------
@app.get("/faq/cafeteria")
async def faq_cafeteria(user=Depends(get_current_user)):
    return await tools.get_cafeteria_timings()


@app.get("/faq/library")
async def faq_library(user=Depends(get_current_user)):
    return await tools.get_library_hours()


@app.get("/faq/events")
async def faq_events(user=Depends(get_current_user)):
    return await tools.get_event_schedule()


# ---------- Notifications (mock) ----------
@app.post("/notify/email")
async def notify_email(payload: NotifyEmailRequest, user=Depends(get_current_user)):
    return await tools.send_email(student_id=payload.student_id, message=payload.message)

