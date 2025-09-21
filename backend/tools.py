"""Async tool implementations for the Campus Admin Agent.

Provides student CRUD, analytics, FAQ, and a mocked notification sender.
All functions are async and work with Motor collections defined in `backend.db`.
"""
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional
from backend import db
from backend.db import normalize_doc
from backend import rag


async def add_student(name: str, student_id: str, department: str, email: str) -> Dict[str, Any]:
    """Insert a new student document and return the normalized document."""
    now = datetime.utcnow()
    # check if student_id already exists; if so, reject to preserve caller-provided ID
    existing = await db.students.find_one({"student_id": student_id})
    if existing:
        return {"error": "duplicate_student_id", "student_id": student_id}
    doc = {
        "name": name,
        "student_id": student_id,
        "department": department,
        "email": email,
        "created_at": now,
        "last_active": now,
    }
    res = await db.students.insert_one(doc)
    doc["_id"] = str(res.inserted_id)
    return doc


async def get_student(student_id: str) -> Optional[Dict[str, Any]]:
    doc = await db.students.find_one({"student_id": student_id})
    return normalize_doc(doc)


async def update_student(student_id: str, field: str, new_value) -> Optional[Dict[str, Any]]:
    await db.students.update_one({"student_id": student_id}, {"$set": {field: new_value, "last_active": datetime.utcnow()}})
    return await get_student(student_id)


async def delete_student(student_id: str) -> Dict[str, Any]:
    # Fetch docs first so we can return details about deleted (for memory/past queries)
    deleted_docs: List[Dict[str, Any]] = []
    try:
        cursor = db.students.find({"student_id": student_id})
        async for d in cursor:
            nd = normalize_doc(d)
            if nd:
                deleted_docs.append(nd)
    except Exception:
        deleted_docs = []

    # Prefer delete_many to ensure all documents with the same student_id are removed
    deleted = 0
    try:
        if hasattr(db.students, "delete_many"):
            res = await db.students.delete_many({"student_id": student_id})
            deleted = getattr(res, "deleted_count", None) or 0
        else:
            # fallback to delete_one for adapters that implement it
            res = await db.students.delete_one({"student_id": student_id})
            deleted = getattr(res, "deleted_count", None) or (res.get("deleted_count") if isinstance(res, dict) else 0)
    except Exception:
        deleted = 0
    return {"deleted_count": int(deleted or 0), "deleted": deleted_docs}


async def list_students(limit: int = 100) -> List[Dict[str, Any]]:
    cursor = db.students.find().sort("created_at", -1).limit(limit)
    out: List[Dict[str, Any]] = []
    async for d in cursor:
        out.append(normalize_doc(d))
    return out


async def delete_all_students() -> Dict[str, Any]:
    """Delete all student records. Works across Mongo and SQLite adapters.

    Returns: {"deleted_count": N}
    """
    # Mongo path supports delete_many
    if hasattr(db.students, "delete_many"):
        res = await db.students.delete_many({})  # type: ignore[attr-defined]
        try:
            count = res.deleted_count
        except Exception:
            count = 0
        return {"deleted_count": int(count)}

    # SQLite adapter fallback: iterate and delete
    deleted = 0
    async for d in db.students.find():
        sid = (d or {}).get("student_id")
        if sid:
            dr = await db.students.delete_one({"student_id": sid})
            try:
                if getattr(dr, "deleted_count", 0):
                    deleted += 1
            except Exception:
                deleted += 1
    return {"deleted_count": deleted}


# ------------------ Analytics ------------------


async def get_total_students() -> int:
    return await db.students.count_documents({})


async def get_students_by_department() -> List[Dict[str, Any]]:
    pipeline = [
        {"$group": {"_id": "$department", "count": {"$sum": 1}}},
        {"$sort": {"count": -1}}
    ]
    out: List[Dict[str, Any]] = []
    async for r in db.students.aggregate(pipeline):
        out.append({"department": r["_id"], "count": r["count"]})
    return out


async def get_recent_onboarded_students(limit: int = 5) -> List[Dict[str, Any]]:
    cursor = db.students.find().sort("created_at", -1).limit(limit)
    out: List[Dict[str, Any]] = []
    async for d in cursor:
        out.append(normalize_doc(d))
    return out


async def get_active_students_last_7_days() -> int:
    since = datetime.utcnow() - timedelta(days=7)
    count = await db.students.count_documents({"last_active": {"$gte": since}})
    return count


# ------------------ FAQ (static / mock) ------------------


async def get_cafeteria_timings() -> Dict[str, str]:
    return {"open": "08:00", "close": "18:00"}


async def get_library_hours() -> Dict[str, str]:
    return {"weekdays": "08:00-22:00", "weekend": "09:00-18:00"}


async def get_event_schedule() -> List[Dict[str, str]]:
    return [
        {"title": "Orientation", "date": "2025-09-30"},
        {"title": "Tech Talk", "date": "2025-10-15"},
    ]


# ------------------ Notifications (mock) ------------------


async def send_email(student_id: str, message: str) -> Dict[str, str]:
    """Mock sending an email by recording it in notifications collection."""
    doc = {"student_id": student_id, "message": message, "sent_at": datetime.utcnow()}
    res = await db.notifications.insert_one(doc)
    return {"status": "mocked", "id": str(res.inserted_id)}


async def list_notifications(limit: int = 100) -> List[Dict[str, Any]]:
    """Return recent notifications (mocked emails)"""
    cursor = db.notifications.find().sort("sent_at", -1).limit(limit)
    out: List[Dict[str, Any]] = []
    async for n in cursor:
        out.append(normalize_doc(n))
    return out


async def get_notifications_for_student(student_id: str) -> List[Dict[str, Any]]:
    cursor = db.notifications.find({"student_id": student_id}).sort("sent_at", -1).limit(100)
    out: List[Dict[str, Any]] = []
    async for n in cursor:
        out.append(normalize_doc(n))
    return out


# ------------------ RAG (PDF search) ------------------


async def rag_search_answer(query: str, k: int = 3) -> Dict[str, Any]:
    """Search the campus knowledge PDF and return top passages with scores."""
    matches = rag.rag_search(query, k=k)
    out = [
        {"passage": text, "score": float(score)}
        for text, score in matches
    ]
    return {"query": query, "results": out}
