"""Agent orchestration: planning, tool-calling, memory, and streaming replies.

This implementation uses a light-weight rule-based planner that recognizes
common intents without requiring an external LLM. It supports tool calling
and streams back responses as SSE formatted chunks via an async generator.

Memory is persisted in the `conversations` collection (or in-memory fallback)
so multi-turn context is preserved across turns.
"""
import os
import json
import re
import uuid
from datetime import datetime
from typing import AsyncGenerator, List, Dict, Any
from dotenv import load_dotenv

load_dotenv()

from backend import tools, db

# Optional Gemini client (used when GOOGLE_API_KEY is set). We import lazily inside function.
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")


# Tool map for dynamic calls
TOOL_MAP = {
    "add_student": tools.add_student,
    "get_student": tools.get_student,
    "update_student": tools.update_student,
    "delete_student": tools.delete_student,
    "list_students": tools.list_students,
    "get_total_students": tools.get_total_students,
    "get_students_by_department": tools.get_students_by_department,
    "get_recent_onboarded_students": tools.get_recent_onboarded_students,
    "get_active_students_last_7_days": tools.get_active_students_last_7_days,
    "get_cafeteria_timings": tools.get_cafeteria_timings,
    "get_library_hours": tools.get_library_hours,
    "get_event_schedule": tools.get_event_schedule,
    "send_email": tools.send_email,
    # notifications tools
    "list_notifications": tools.list_notifications,
    "get_notifications_for_student": tools.get_notifications_for_student,
    "delete_all_students": tools.delete_all_students,
}


async def _resolve_last_student_id_from_memory(session_id: str) -> str | None:
    """Heuristic: look back over recent tool results to find a student_id.

    We scan recent 'system' messages that store serialized tool_results, preferring the
    latest add_student/get_student/update_student outputs.
    """
    cursor = db.conversations.find({"session_id": session_id or "default"}).sort("ts", -1).limit(10)
    async for r in cursor:
        if r.get("role") != "system":
            continue
        try:
            data = json.loads(r.get("content") or "[]")
            if isinstance(data, list):
                for item in reversed(data):
                    name = (item or {}).get("name")
                    out = (item or {}).get("output")
                    if name in {"add_student", "get_student", "update_student"} and isinstance(out, dict):
                        sid = out.get("student_id")
                        if sid:
                            return sid
        except Exception:
            continue
    return None


async def _resolve_last_added_student_id(session_id: str) -> str | None:
    """Find the most recent add_student result's student_id from conversation memory."""
    cursor = db.conversations.find({"session_id": session_id or "default"}).sort("ts", -1).limit(20)
    async for r in cursor:
        if r.get("role") != "system":
            continue
        try:
            data = json.loads(r.get("content") or "[]")
            if isinstance(data, list):
                for item in reversed(data):
                    if (item or {}).get("name") == "add_student":
                        out = (item or {}).get("output") or {}
                        sid = (out or {}).get("student_id")
                        if sid:
                            return sid
        except Exception:
            continue
    return None


async def _collect_recent_deleted_students(session_id: str, max_items: int = 5) -> List[Dict[str, Any]]:
    """Collect a few recently deleted students from stored tool results."""
    collected: List[Dict[str, Any]] = []
    cursor = db.conversations.find({"session_id": session_id or "default"}).sort("ts", -1).limit(50)
    async for r in cursor:
        if r.get("role") != "system":
            continue
        try:
            data = json.loads(r.get("content") or "[]")
            if isinstance(data, list):
                for item in reversed(data):
                    if (item or {}).get("name") == "delete_student":
                        out = (item or {}).get("output") or {}
                        deleted = out.get("deleted") or []
                        for d in deleted:
                            collected.append({
                                "student_id": d.get("student_id"),
                                "name": d.get("name"),
                                "department": d.get("department"),
                                "email": d.get("email"),
                            })
                            if len(collected) >= max_items:
                                return collected
        except Exception:
            continue
    return collected


async def simple_planner(session_id: str, message: str) -> Dict[str, Any]:
    """Heuristic planner for common campus admin intents.

    Returns a dict: {"tool_calls": [...], "final_user_message": str}
    """
    # Normalize user message (handle non-breaking spaces and trim)
    msg = (message or "").replace("\u00A0", " ").replace("\u2007", " ").replace("\u202F", " ").strip()
    low = msg.lower()
    # simple typo normalization for common cases
    norm = (
        low
        .replace(" sll ", " all ")
        .replace(" studnts", " students")
        .replace(" stdent", " student")
    )
    # Build a normalized message string for KV extraction specifically:
    # - Insert a space after 'email' if the email address sticks to it (e.g., 'emailali@x.com')
    # - Normalize student id key variants to 'student_id '
    import re as _re
    msg_norm = msg
    msg_norm = _re.sub(r"\b(email)(?=[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+)", r"\1 ", msg_norm, flags=_re.IGNORECASE)
    msg_norm = _re.sub(r"\b(student[_ ]?id|studentid|studetnid|sid|roll(?:no)?)\b\s*", "student_id ", msg_norm, flags=_re.IGNORECASE)
    msg_norm = _re.sub(r"\b(dept)\b\s*", "department ", msg_norm, flags=_re.IGNORECASE)
    calls: List[Dict[str, Any]] = []
    # Helper: parse simple key/value pairs like "name ali department cs email a@b.com student_id 123"
    def parse_kv_pairs(s: str) -> Dict[str, str]:
        # Accept common synonyms/typos for keys and map to canonical names
        keys = [
            "name",
            "student_id", "studentid", "student id", "sid", "roll", "rollno", "studetnid", "id",
            "department", "dept",
            "email",
        ]
        alias_map = {
            "studentid": "student_id",
            "student id": "student_id",
            "sid": "student_id",
            "roll": "student_id",
            "rollno": "student_id",
            "studetnid": "student_id",
            "id": "student_id",
            "dept": "department",
        }
        # find key positions
        import re
        positions = []
        for k in keys:
            for m in re.finditer(r"\b" + re.escape(k) + r"\b", s, flags=re.IGNORECASE):
                positions.append((m.start(), k, m.end()))
        if not positions:
            return {}
        positions.sort()
        tmp: Dict[str, str] = {}
        for idx, (pos, k, endpos) in enumerate(positions):
            next_start = positions[idx+1][0] if idx+1 < len(positions) else len(s)
            val = s[endpos:next_start].strip()
            # strip punctuation
            val = val.strip(' ,;:\"\'')
            key_lower = k.lower()
            canon = alias_map.get(key_lower, key_lower)
            tmp[canon] = val
        return tmp

    # ---------------- Strict validation helpers for add_student ----------------
    def _clean_name(n: str) -> str:
        return re.sub(r"\s+", " ", (n or "").strip()).title()

    def _clean_dept(d: str) -> str:
        return re.sub(r"\s+", " ", (d or "").strip()).title()

    def _is_valid_email(e: str) -> bool:
        return bool(re.match(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$", e or ""))

    def validate_student_fields(name: str | None, sid: str | None, dept: str | None, email: str | None):
        errors = []
        cleaned = {}
        # Required checks
        if not name or not _clean_name(name):
            errors.append("missing: name")
        else:
            nn = _clean_name(name)
            # Disallow email-like or keywords in name
            if "@" in nn or re.search(r"\b(email|department|student)\b", nn, flags=re.IGNORECASE):
                errors.append("invalid: name must be only the student's full name")
            else:
                cleaned["name"] = nn
        if not sid or not sid.strip():
            errors.append("missing: student_id")
        else:
            cleaned["student_id"] = sid.strip()
        if not dept or not _clean_dept(dept):
            errors.append("missing: department")
        else:
            dd = _clean_dept(dept)
            if "@" in dd:
                errors.append("invalid: department must be a department name (not an email)")
            else:
                cleaned["department"] = dd
        if not email or not _is_valid_email(email):
            errors.append("missing/invalid: email")
        else:
            cleaned["email"] = email.strip()
        return (len(errors) == 0), errors, cleaned

    # (KV-based add moved after pattern-based add)
        # ---------- Notifications ----------
    if not calls:
        m = re.search(r"send\s+email\s+to\s+(?P<id>\S+)\s*:\s*(?P<msg>.+)$", msg, flags=re.IGNORECASE)
        if m:
            calls.append({
                "name": "send_email",
                "args": {"student_id": m.group("id"), "message": m.group("msg").strip()}
            })

    # ---------- Update student (explicit and pronoun), prioritized before add ----------
    # Support multiple fields in one message: e.g.
    #   "update student S1001 name John Doe email john@x.com department Data Science"
    #   "update his email to john@x.com name to John Doe dept to DS"
    def _parse_update_body(body: str) -> Dict[str, str]:
        # Tokenize and extract values for name/email/department until next key
        keys = ["name", "email", "department", "dept"]
        alias = {"dept": "department"}
        # Insert spaces after keywords if missing and normalize separators
        b = re.sub(r"\s+to\s+", " ", body, flags=re.IGNORECASE)
        # Find all key positions
        positions = []
        for k in keys:
            for m0 in re.finditer(r"\b" + re.escape(k) + r"\b", b, flags=re.IGNORECASE):
                positions.append((m0.start(), k, m0.end()))
        if not positions:
            return {}
        positions.sort()
        out: Dict[str, str] = {}
        for i, (start, k, endpos) in enumerate(positions):
            nxt = positions[i+1][0] if i+1 < len(positions) else len(b)
            val = b[endpos:nxt].strip()
            # trim common punctuation
            val = val.strip(" ,;:\"'")
            canon = alias.get(k.lower(), k.lower())
            if val:
                out[canon] = val
        return out

    # Explicit: update student <id> ...
    if not calls:
        m_upd_multi = re.search(r"update\s+student\s+(?P<id>\S+)\s+(?P<body>.+)$", msg, flags=re.IGNORECASE)
        if m_upd_multi:
            sid = m_upd_multi.group("id")
            body = m_upd_multi.group("body")
            fields = _parse_update_body(body)
            if fields:
                # Emit one tool call per field (stable order)
                for field in ("name", "email", "department"):
                    if field in fields:
                        calls.append({"name": "update_student", "args": {"student_id": sid, "field": field, "new_value": fields[field]}})
            else:
                # Fallback to single-field pattern
                m_one = re.search(r"^(?P<field>name|email|department)\s+(?:to\s+)?(?P<value>.+)$", body, flags=re.IGNORECASE)
                if m_one:
                    calls.append({"name": "update_student", "args": {"student_id": sid, "field": m_one.group("field"), "new_value": m_one.group("value").strip()}})

    # Pronoun-based: update his/her/their ...
    if not calls:
        m2_upd_multi = re.search(r"update\s+(?:his|her|their)\s+(?P<body>.+)$", msg, flags=re.IGNORECASE)
        if m2_upd_multi:
            sid = await _resolve_last_student_id_from_memory(session_id)
            if sid:
                fields = _parse_update_body(m2_upd_multi.group("body"))
                if fields:
                    for field in ("name", "email", "department"):
                        if field in fields:
                            calls.append({"name": "update_student", "args": {"student_id": sid, "field": field, "new_value": fields[field]}})
                else:
                    m2_one = re.search(r"(?P<field>name|email|department)\s+(?:to\s+)?(?P<value>.+)$", m2_upd_multi.group("body"), flags=re.IGNORECASE)
                    if m2_one:
                        calls.append({"name": "update_student", "args": {"student_id": sid, "field": m2_one.group("field"), "new_value": m2_one.group("value").strip()}})

    # ---------- Memory Q&A: Recently added student ----------
    if not calls and re.search(r"(which|who)\s+(?:student\s+)?(?:did\s+)?(?:i\s+)?(add|register)\s+recently", low):
        sid = await _resolve_last_added_student_id(session_id)
        if sid:
            calls.append({"name": "get_student", "args": {"student_id": sid}})
        else:
            return {"tool_calls": [], "final_user_message": message, "assistant_message": "I couldn't find a recently added student in this session."}

    # Pronoun-based info: what's his email/name/department
    if not calls and re.search(r"(what\s+is|what's|show)\s+(?:his|her|their)\s+(email|name|department)\b", low):
        sid = await _resolve_last_student_id_from_memory(session_id)
        if sid:
            calls.append({"name": "get_student", "args": {"student_id": sid}})
        else:
            return {"tool_calls": [], "final_user_message": message, "assistant_message": "Which student are you referring to? Please mention the ID."}

    # Past/deleted students summary
    if not calls and ("past students" in low or "deleted students" in low or re.search(r"who\s+did\s+i\s+delete", low)):
        deleted = await _collect_recent_deleted_students(session_id)
        if not deleted:
            return {"tool_calls": [], "final_user_message": message, "assistant_message": "I don't have any deleted students recorded in this session."}
        lines = [f"- {d.get('student_id')} | {d.get('name')} | {d.get('department')} | {d.get('email')}" for d in deleted]
        return {"tool_calls": [], "final_user_message": message, "assistant_message": "Recently deleted students:\n" + "\n".join(lines)}

    # ---------- Add student (flexible parsing) ----------
    add_patterns = [
        # High-priority: handle full form with email and id explicitly present
        r"add\s+student\s+(?P<name>[^\n\r]+?)\s+in\s+(?P<dept>[^\n\r]+?)\s+email\s+(?P<email>\S+)\s+id\s+(?P<id>\S+)",
        # Capture department non-greedily and stop before common trailing tokens (email/id) or end
        r"add\s+(?:a\s+)?student(?:\s+named|\s+with\s+name)?\s+(?P<name>[A-Za-z .'-]+)(?:\s+in|\s+from|\s+of|\s+in\s+the)\s+(?P<dept>[A-Za-z &'-]+?)(?=\s+(?:email|id|student[_ ]?id)\b|$)",
        r"register\s+student\s+(?P<id>\S+)\s+(?P<name>[A-Za-z .'-]+)\s+(?P<dept>\S+)\s+(?P<email>\S+)",
        r"add\s+student\s+(?P<id>\S+)\s+(?P<name>[A-Za-z .'-]+)\s+(?P<dept>\S+)\s+(?P<email>\S+)",
    ]
    # Only attempt pattern-based add if we haven't already decided on a tool call
    if not calls:
        for pat in add_patterns:
            # Use original normalized message (msg) with IGNORECASE for richer capture
            m = re.search(pat, msg, flags=re.IGNORECASE)
            if m:
                gd = m.groupdict()
                name = (gd.get("name") or "").strip()
                dept = (gd.get("dept") or "").strip()
                sid = gd.get("id")
                email = gd.get("email")
                # If ID/email weren't captured by the primary pattern, try to extract from the full message
                if not email:
                    m_email = re.search(r"\bemail\s+([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+)", msg, flags=re.IGNORECASE)
                    if m_email:
                        email = m_email.group(1)
                if not sid:
                    m_id = re.search(r"\b(?:id|student[_ ]?id|sid|roll(?:no)?)\s+([A-Za-z0-9_-]+)", msg, flags=re.IGNORECASE)
                    if m_id:
                        sid = m_id.group(1)
                # Validate strictly; if any required missing/invalid, ask for info instead of calling tool
                ok, errs, cleaned = validate_student_fields(name, sid, dept, email)
                if not ok:
                    # try heuristics similar to kv handling
                    if any(e.startswith("missing: student_id") for e in errs):
                        import uuid as _uuid
                        sid = sid or f"S{_uuid.uuid4().hex[:8].upper()}"
                    if any(e.startswith("missing: department") for e in errs):
                        dept = dept or "General"
                    if any(e.startswith("missing/invalid: email") for e in errs) and name:
                        local = re.sub(r"[^a-z0-9]+", ".", name.lower()).strip(".")
                        email = email or f"{local}@example.edu"
                    if any(e.startswith("missing: name") for e in errs) and email:
                        local = email.split("@")[0]
                        name = re.sub(r"[._+-]+", " ", local).title()

                    ok2, errs2, cleaned2 = validate_student_fields(name, sid, dept, email)
                    ok, errs, cleaned = ok2, errs2, cleaned2
                    if not ok:
                        missing_msg = "; ".join(errs)
                        return {"tool_calls": [], "final_user_message": message, "assistant_message": f"To add a student, please provide valid values for: name, student_id, department, email. Issues: {missing_msg}."}
                calls.append({
                    "name": "add_student",
                    "args": cleaned,
                })
                break

    # ---------- KV-based Add (fallback after patterns) ----------
    if not calls:
        kv = parse_kv_pairs(msg_norm)
        add_intent = re.search(r"\b(add|register|create|enroll)\b", low)
        if add_intent and kv and ("student_id" in kv or "name" in kv or "department" in kv or "email" in kv):
            ok, errs, cleaned = validate_student_fields(kv.get("name"), kv.get("student_id"), kv.get("department"), kv.get("email"))
            if not ok:
                # Try to fill missing pieces using heuristics
                if any(e.startswith("missing: student_id") for e in errs):
                    import uuid as _uuid
                    cleaned.setdefault("student_id", f"S{_uuid.uuid4().hex[:8].upper()}")
                if any(e.startswith("missing: name") for e in errs) and kv.get("email"):
                    local = kv.get("email").split("@")[0]
                    nn = re.sub(r"[._+-]+", " ", local).title()
                    cleaned.setdefault("name", nn)
                if any(e.startswith("missing: department") for e in errs):
                    cleaned.setdefault("department", "General")
                if any(e.startswith("missing/invalid: email") for e in errs) and cleaned.get("name"):
                    local = re.sub(r"[^a-z0-9]+", ".", cleaned.get("name").lower()).strip(".")
                    cleaned.setdefault("email", f"{local}@example.edu")

                ok2, errs2, cleaned2 = validate_student_fields(cleaned.get("name"), cleaned.get("student_id"), cleaned.get("department"), cleaned.get("email"))
                ok, errs, cleaned = ok2, errs2, cleaned2

            if not ok:
                missing_msg = "; ".join(errs)
                return {"tool_calls": [], "final_user_message": message, "assistant_message": f"To add a student, please provide valid values for: name, student_id, department, email. Issues: {missing_msg}."}

            calls.append({
                "name": "add_student",
                "args": cleaned,
            })

    # ---------- Get student by ID ----------
    if not calls and ("get student" in low or "find student" in low or "show student" in low):
        # Prefer explicit pattern first; run regex on original msg so captured IDs keep their case
        m = re.search(r"(?:get|find|show)\s+student\s+(?P<id>[A-Za-z0-9_-]+)", msg, flags=re.IGNORECASE)
        if m:
            calls.append({"name": "get_student", "args": {"student_id": m.group("id")}})
        else:
            token_id = None
            for t in re.findall(r"\b[\w-]+\b", msg):
                if (t.upper().startswith("S") and any(ch.isdigit() for ch in t)) or t.isdigit():
                    token_id = t
                    break
            if token_id:
                calls.append({"name": "get_student", "args": {"student_id": token_id}})

    # ---------- Notifications queries ----------
    if not calls and re.search(r"sent (?:to|emails?)|who did i email|who was emailed|show notifications|notifications for", low):
        # try to extract student_id
        m = re.search(r"notifications? for\s+(?P<id>\S+)", msg, flags=re.IGNORECASE)
        if m:
            calls.append({"name": "get_notifications_for_student", "args": {"student_id": m.group("id")}})
        else:
            calls.append({"name": "list_notifications", "args": {}})

    # (Update handlers moved earlier)

    # ---------- Delete student ----------
    # Support 'delete student <id>' and 'remove student <id>' and 'delete <id>'
    m = re.search(r"(?:delete|remove)\s+student\s+(?P<id>\S+)", msg, flags=re.IGNORECASE)
    if not calls and m:
        calls.append({"name": "delete_student", "args": {"student_id": m.group("id")}})
    if not calls:
        m2 = re.search(r"(?:delete|remove)\s+(?P<id>S?[A-Za-z0-9_-]+)\b", msg, flags=re.IGNORECASE)
        if m2 and not re.search(r"\b(all|every|students|records)\b", low):
            calls.append({"name": "delete_student", "args": {"student_id": m2.group("id")}})

    # Pronoun-based delete: "delete him"
    if not calls and re.search(r"delete\s+(?:him|her|them)\b", low):
        sid = await _resolve_last_student_id_from_memory(session_id)
        if sid:
            calls.append({"name": "delete_student", "args": {"student_id": sid}})

    # ---------- List students ----------
    if not calls and ("list students" in low or "list all students" in low or "show all students" in low or low.strip() == "all students"):
        calls.append({"name": "list_students", "args": {"limit": 100000}})

    # ---------- Analytics ----------
    if not calls and ("total students" in low or "how many students" in low):
        calls.append({"name": "get_total_students", "args": {}})

    if not calls and ("students by department" in low or "by department" in low):
        calls.append({"name": "get_students_by_department", "args": {}})

    if not calls and ("recent onboarded" in low or "recent students" in low):
        calls.append({"name": "get_recent_onboarded_students", "args": {"limit": 5}})

    if not calls and ("active last 7 days" in low or "active in last 7 days" in low):
        calls.append({"name": "get_active_students_last_7_days", "args": {}})

    # ---------- Bulk delete students ----------
    # Bulk delete: english variants (with typo-normalization) and simple Urdu cues
    bulk_text = norm
    if not calls and (
        "delete all students" in bulk_text
        or "remove all students" in bulk_text
        or "remove every student" in bulk_text
        or "clear students" in bulk_text
        or "clear student records" in bulk_text
        or (("sab" in low or "tamam" in low) and ("student" in low or "students" in low) and ("delete" in low or "remove" in low or "clear" in low))
    ):
        calls.append({"name": "delete_all_students", "args": {}})

    # ---------- RAG-triggered queries (policies, syllabus, schedules beyond simple FAQs) ----------
    rag_keywords = ["policy", "policies", "handbook", "syllabus", "curriculum", "fees", "deadline", "scholarship", "grading", "attendance"]
    if not calls and any(k in low for k in rag_keywords):
        calls.append({"name": "rag_search_answer", "args": {"query": message, "k": 3}})

    # ---------- Notifications ----------
    if not calls:
        m = re.search(r"send\s+email\s+to\s+(?P<id>\S+)\s*:\s*(?P<msg>.+)$", msg, flags=re.IGNORECASE)
        if m:
            calls.append({
                "name": "send_email",
                "args": {"student_id": m.group("id"), "message": m.group("msg").strip()}
            })

    return {"tool_calls": calls, "final_user_message": message}


async def execute_tool_call(call: Dict[str, Any]) -> Dict[str, Any]:
    name = call.get("name")
    args = call.get("args", {}) or {}
    fn = TOOL_MAP.get(name)
    if not fn:
        return {"name": name, "error": "unknown tool"}
    try:
        out = await fn(**args)
        return {"name": name, "output": out}
    except Exception as e:
        return {"name": name, "error": str(e)}


def sse_format(data: str) -> str:
    return f"data: {data}\n\n"


async def generate_streaming_response(prompt_text: str) -> AsyncGenerator[str, None]:
    """A simple streaming generator that yields the prompt text in chunks.

    This is a fallback when no external model is configured. In each yielded
    event we include a 'token' field for incremental assembly on the client.
    """
    # naive chunking
    text = prompt_text
    chunk_size = 80
    for i in range(0, len(text), chunk_size):
        chunk = text[i:i+chunk_size]
        payload = json.dumps({"token": chunk})
        yield sse_format(payload)
    # done event
    yield sse_format(json.dumps({"event": "done"}))


def _format_memory_snippets(snippets: List[Dict[str, Any]]) -> str:
    try:
        return json.dumps(snippets, default=str)
    except Exception:
        return str(snippets)


def _format_confirmations(tool_results: List[Dict[str, Any]]) -> str:
    parts: List[str] = []
    for tr in tool_results:
        name = tr.get("name")
        out = tr.get("output")
        if name == "add_student" and isinstance(out, dict):
            if out.get("error"):
                sid = out.get("student_id") or out.get("id")
                parts.append(f"Student ID already exists: {sid}.")
            else:
                parts.append(f"Added student {out.get('name')} (id={out.get('student_id')}).")
        elif name == "delete_student" and isinstance(out, dict):
            parts.append(f"Deleted {out.get('deleted_count', 0)} student(s).")
        elif name == "update_student" and isinstance(out, dict):
            parts.append(f"Updated student {out.get('student_id')}: new data saved.")
        elif name == "get_student" and isinstance(out, dict):
            details = (
                f"Student details:\n"
                f"- Name: {out.get('name')}\n"
                f"- ID: {out.get('student_id')}\n"
                f"- Department: {out.get('department')}\n"
                f"- Email: {out.get('email')}\n"
                f"- Created: {out.get('created_at')}\n"
                f"- Last active: {out.get('last_active')}"
            )
            parts.append(details)
        elif name == "send_email" and isinstance(out, dict):
            parts.append(f"Mock email sent (id={out.get('id')}).")
        elif name == "list_notifications" and isinstance(out, list):
            parts.append(f"Found {len(out)} notification(s).")
        elif name == "get_notifications_for_student" and isinstance(out, list):
            parts.append(f"Found {len(out)} notification(s) for that student.")
        elif name == "list_students" and isinstance(out, list):
            parts.append(f"Listing {len(out)} students.")
        elif name == "get_total_students" and isinstance(out, int):
            parts.append(f"Total students: {out}.")
        elif name == "get_students_by_department" and isinstance(out, list):
            try:
                # Show top 3 departments for brevity
                top = ", ".join([f"{d.get('department')}: {d.get('count')}" for d in (out[:3] if isinstance(out, list) else [])])
                suffix = " (top 3)" if len(out) > 3 else ""
                parts.append(f"Students by department: {top}{suffix}.")
            except Exception:
                parts.append("Students by department computed.")
        elif name == "get_recent_onboarded_students" and isinstance(out, list):
            try:
                ids = ", ".join([str(s.get('student_id')) for s in out[:5]])
                parts.append(f"Recent onboarded ({len(out)}): {ids}.")
            except Exception:
                parts.append(f"Recent onboarded: {len(out)} student(s).")
        elif name == "get_active_students_last_7_days" and isinstance(out, int):
            parts.append(f"Active in last 7 days: {out} student(s).")
        elif name == "rag_search_answer" and isinstance(out, dict):
            try:
                results = out.get("results") or []
                if results:
                    first = results[0]
                    snippet = (first.get("passage") or "")[:180].strip()
                    parts.append(f"Answer from campus docs: {snippet}...")
                else:
                    parts.append("No relevant answer found in campus docs.")
            except Exception:
                parts.append("RAG search completed.")
        else:
            # Generic summary
            try:
                parts.append(f"{name}: {str(out)}")
            except Exception:
                parts.append(name)
    return " ".join(parts) or "OK."


async def _generate_model_reply(session_id: str, user_message: str, recent: List[Dict[str, Any]], tool_results: List[Dict[str, Any]]) -> str:
    """Generate a conversational reply.

    If tool_results are present, prefer concise, human-friendly confirmations (no raw logs).
    Otherwise, use Gemini when available; fallback to a deterministic reply.
    """
    # If tools ran, craft confirmations without exposing raw memory or logs
    if tool_results:
        return _format_confirmations(tool_results)

    memory_text = _format_memory_snippets(recent)

    system_prompt = (
        "You are the Campus Admin Agent. Be helpful and concise."
        " If tool outputs are present, summarize them and answer the user."
    )

    if not GOOGLE_API_KEY:
        # Fallback: compose a deterministic response in a friendly, admin-assistant tone
        if not user_message:
            return "Hi! I'm your Campus Admin assistant. How can I help you today?"
        # Provide a short, helpful acknowledgement and next-steps guidance
        return (
            "I'm your Campus Admin assistant. I can help you add/get/update/delete students, "
            "run analytics, send notifications, and answer campus FAQs. "
            f"You said: '{user_message}'. If this is a request, I will handle it. "
            "Otherwise, ask me something like 'list all students' or 'students by department'."
        )

    try:
        # Lazy import to avoid hard dependency when key isn't set
        from google.genai import Client
        client = Client(api_key=GOOGLE_API_KEY)
        model = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Context: {memory_text}\n\nUser: {user_message}"},
        ]
        # Using a basic non-stream call; we will stream ourselves by chunking
        resp = client.responses.generate(model=model, input=messages)
        text = resp.output_text if hasattr(resp, "output_text") else str(resp)
        return text
    except Exception:
        # On any SDK failure, fallback to deterministic response
        return user_message if user_message else "How can I help you with campus admin tasks?"


async def handle_chat(session_id: str, message: str):
    # persist user message
    await db.conversations.insert_one({
        "session_id": session_id or "default",
        "role": "user",
        "content": message,
        "ts": datetime.utcnow()
    })

    # Optional: Delegate to LangChain agent when enabled
    try:
        if os.getenv("USE_LANGCHAIN_AGENT", "0").strip() in {"1", "true", "yes"}:
            from backend import lc_agent  # local optional module
            try:
                final_text = await lc_agent.run_agent(session_id or "default", message)
            except Exception as e:
                # Fallback to heuristic planner when LC is misconfigured
                final_text = f"(LC agent unavailable, falling back) {message}"
            # persist assistant reply
            await db.conversations.insert_one({
                "session_id": session_id or "default",
                "role": "assistant",
                "content": final_text,
                "ts": datetime.utcnow()
            })
            return generate_streaming_response(final_text)
    except Exception:
        # In case of import/config error, continue to heuristic flow
        pass

    # plan tools
    plan = await simple_planner(session_id, message)
    tool_calls = plan.get("tool_calls", [])
    assistant_message = plan.get("assistant_message")
    tool_results = []
    for call in tool_calls:
        tool_results.append(await execute_tool_call(call))

    # save tool results into conversation (serialize non-JSON types safely)
    if tool_results:
        safe_content = json.dumps(tool_results, default=str)
        await db.conversations.insert_one({
            "session_id": session_id or "default",
            "role": "system",
            "content": safe_content,
            "ts": datetime.utcnow()
        })

    # gather recent memory
    recent = []
    cursor = db.conversations.find({"session_id": session_id or "default"}).sort("ts", -1).limit(6)
    async for r in cursor:
        recent.append({"role": r.get("role"), "content": r.get("content")})
    recent = list(reversed(recent))

    # If planner produced a direct assistant message (e.g., validation prompt), return that without LLM
    if assistant_message and not tool_results:
        # store assistant reply to memory
        await db.conversations.insert_one({
            "session_id": session_id or "default",
            "role": "assistant",
            "content": assistant_message,
            "ts": datetime.utcnow()
        })
        return generate_streaming_response(assistant_message)

    # Create a conversational reply (Gemini if available, otherwise fallback)
    final_text = await _generate_model_reply(session_id, message, recent, tool_results)

    return generate_streaming_response(final_text)
