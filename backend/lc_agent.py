"""LangChain-based Campus Admin Agent (optional).

- Wraps existing async tools in LangChain Tools
- Builds an agent that can infer intents from natural language
- Injects recent conversation turns as context for pronoun resolution

Enable by setting environment variables:
  USE_LANGCHAIN_AGENT=1
  OPENAI_API_KEY=...  (required for ChatOpenAI)

Falls back to the heuristic agent if not enabled or misconfigured.
"""
from __future__ import annotations
import os
import asyncio
from typing import Any, Dict, List

from backend import tools as app_tools
from backend import db

# LangChain core
from langchain_openai import ChatOpenAI
from langchain.tools import Tool
from langchain.agents import AgentExecutor, create_tool_calling_agent
from langchain.prompts import ChatPromptTemplate, MessagesPlaceholder


async def _get_chat_history_text(session_id: str, limit: int = 10) -> str:
    """Load the last N messages from DB and render as a simple text transcript."""
    lines: List[str] = []
    cursor = db.conversations.find({"session_id": session_id or "default"}).sort("ts", -1).limit(limit)
    recents: List[Dict[str, Any]] = []
    async for r in cursor:
        recents.append(r)
    for r in reversed(recents):
        role = r.get("role", "user")
        content = r.get("content", "")
        # Avoid dumping raw tool JSON; summarize minimally
        if role == "system" and content and content.startswith("["):
            lines.append("assistant: [tool results saved]")
        else:
            lines.append(f"{role}: {content}")
    return "\n".join(lines)


def _make_tools() -> List[Tool]:
    """Build LangChain Tool wrappers around our async tool functions."""
    return [
        Tool.from_function(
            name="add_student",
            description="Add a student. Args: name(str), student_id(str), department(str), email(str).",
            func=lambda **kw: asyncio.get_event_loop().run_until_complete(app_tools.add_student(**kw)),
            coroutine=app_tools.add_student,
        ),
        Tool.from_function(
            name="get_student",
            description="Get a student by student_id.",
            func=lambda student_id: asyncio.get_event_loop().run_until_complete(app_tools.get_student(student_id=student_id)),
            coroutine=app_tools.get_student,
        ),
        Tool.from_function(
            name="update_student",
            description="Update a field (name|email|department) for a given student_id. Args: student_id, field, new_value.",
            func=lambda **kw: asyncio.get_event_loop().run_until_complete(app_tools.update_student(**kw)),
            coroutine=app_tools.update_student,
        ),
        Tool.from_function(
            name="delete_student",
            description="Delete a student by student_id.",
            func=lambda student_id: asyncio.get_event_loop().run_until_complete(app_tools.delete_student(student_id=student_id)),
            coroutine=app_tools.delete_student,
        ),
        Tool.from_function(
            name="list_students",
            description="List all students. Optional arg: limit (int).",
            func=lambda **kw: asyncio.get_event_loop().run_until_complete(app_tools.list_students(**kw)),
            coroutine=app_tools.list_students,
        ),
        Tool.from_function(
            name="get_total_students",
            description="Return the total number of students.",
            func=lambda: asyncio.get_event_loop().run_until_complete(app_tools.get_total_students()),
            coroutine=lambda: app_tools.get_total_students(),
        ),
        Tool.from_function(
            name="get_students_by_department",
            description="Return counts of students by department.",
            func=lambda: asyncio.get_event_loop().run_until_complete(app_tools.get_students_by_department()),
            coroutine=lambda: app_tools.get_students_by_department(),
        ),
        Tool.from_function(
            name="get_recent_onboarded_students",
            description="Return the most recently onboarded students. Optional arg: limit (int).",
            func=lambda **kw: asyncio.get_event_loop().run_until_complete(app_tools.get_recent_onboarded_students(**kw)),
            coroutine=app_tools.get_recent_onboarded_students,
        ),
        Tool.from_function(
            name="get_active_students_last_7_days",
            description="Return count of students active in the last 7 days.",
            func=lambda: asyncio.get_event_loop().run_until_complete(app_tools.get_active_students_last_7_days()),
            coroutine=lambda: app_tools.get_active_students_last_7_days(),
        ),
        Tool.from_function(
            name="send_email",
            description="Send a notification email (mock). Args: student_id, message.",
            func=lambda **kw: asyncio.get_event_loop().run_until_complete(app_tools.send_email(**kw)),
            coroutine=app_tools.send_email,
        ),
        Tool.from_function(
            name="rag_search_answer",
            description="Answer campus FAQs from the knowledge PDF using RAG. Arg: query (str), optional k (int).",
            func=lambda **kw: asyncio.get_event_loop().run_until_complete(app_tools.rag_search_answer(**kw)),
            coroutine=app_tools.rag_search_answer,
        ),
        Tool.from_function(
            name="list_notifications",
            description="List recently sent notifications.",
            func=lambda **kw: asyncio.get_event_loop().run_until_complete(app_tools.list_notifications(**kw)),
            coroutine=app_tools.list_notifications,
        ),
        Tool.from_function(
            name="get_notifications_for_student",
            description="List notifications sent to a specific student. Arg: student_id.",
            func=lambda student_id: asyncio.get_event_loop().run_until_complete(app_tools.get_notifications_for_student(student_id=student_id)),
            coroutine=app_tools.get_notifications_for_student,
        ),
        Tool.from_function(
            name="delete_all_students",
            description="Dangerous: Delete ALL student records.",
            func=lambda: asyncio.get_event_loop().run_until_complete(app_tools.delete_all_students()),
            coroutine=lambda: app_tools.delete_all_students(),
        ),
    ]


def _build_prompt() -> ChatPromptTemplate:
    system = (
        "You are the Campus Admin Agent. Parse unstructured user input to decide the intent. "
        "Use tools to perform: student CRUD, analytics, campus FAQ RAG, and notifications. "
        "If details are missing, ask a concise clarification. Maintain context from chat_history to resolve pronouns. "
        "Be precise and helpful. Output concise, human-friendly responses."
    )
    return ChatPromptTemplate.from_messages(
        [
            ("system", system),
            ("system", "Conversation so far:\n{chat_history}"),
            ("human", "{input}"),
            MessagesPlaceholder("agent_scratchpad"),
        ]
    )


async def run_agent(session_id: str, message: str) -> str:
    """Run the LangChain agent for a single user message and return the final answer text."""
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY not set for LangChain agent")

    chat_history = await _get_chat_history_text(session_id, limit=10)

    llm = ChatOpenAI(
        model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        temperature=0.2,
        streaming=False,
    )

    tools = _make_tools()
    prompt = _build_prompt()
    agent = create_tool_calling_agent(llm, tools, prompt)
    executor = AgentExecutor(agent=agent, tools=tools, verbose=False)

    # Invoke synchronously via thread-safe loop runner because AgentExecutor may be sync
    def _invoke_sync():
        return executor.invoke({
            "input": message,
            "chat_history": chat_history,
        })

    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, _invoke_sync)
    # result is a dict with 'output' key
    return str(result.get("output", ""))
