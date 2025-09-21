import asyncio
import json
from typing import Optional

from backend import agent


async def _process_command(cmd: str, session_id: str = "cli"):
    cmd = (cmd or "").strip()
    if not cmd:
        return
    # quick check command to list DB config / verify connection
    if cmd.strip().lower() in ("checkdb", "dbcheck"):
        try:
            # try a lightweight DB op: count students
            cnt = await agent.execute_tool_call({"name": "get_total_students", "args": {}})
            return {"ok": True, "students_count": cnt.get("output")}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    plan = await agent.simple_planner(session_id, cmd)
    tool_calls = plan.get("tool_calls", [])
    assistant_message = plan.get("assistant_message")
    if assistant_message:
        # surface assistant hints to the user immediately
        print("Assistant:", assistant_message)
    if tool_calls:
        results = []
        for call in tool_calls:
            res = await agent.execute_tool_call(call)
            results.append(res)
        # return JSON-serializable results (strip datetime objects)
        def _serial(v):
            try:
                import datetime
                if isinstance(v, datetime.datetime):
                    return v.isoformat()
            except Exception:
                pass
            return str(v)

        simple_results = []
        for r in results:
            out = r.get("output")
            # convert nested datetimes/objects to strings
            simple_results.append({"name": r.get("name"), "output": out})
        try:
            print("Tool results:")
            print(json.dumps(simple_results, indent=2, default=_serial))
        except Exception:
            print(simple_results)
        return simple_results

    # no tool calls -> forward to chat handler (streams)
    gen = await agent.handle_chat(session_id or "cli", cmd)
    # handle async generator streaming SSE chunks
    if hasattr(gen, "__aiter__"):
        assembled = ""
        async for chunk in gen:
            try:
                payload = chunk.replace("data:", "").strip()
                obj = json.loads(payload)
                if "token" in obj:
                    print(obj["token"], end="", flush=True)
                    assembled += obj["token"]
                else:
                    # other events
                    print("\nEVENT:", obj)
            except Exception:
                # fallback print
                print(chunk)
        print()  # newline
        print("Reply:", assembled)
        return assembled
    else:
        # synchronous fallback
        print("Reply:", str(gen))
        return str(gen)


def process_command(cmd: str, session_id: Optional[str] = None):
    """Synchronous wrapper usable from a normal terminal loop or tests."""
    return asyncio.get_event_loop().run_until_complete(_process_command(cmd, session_id or "cli"))


def main():
    print("Campus Admin CLI Agent — type commands (add/update/delete/get/list). Ctrl-C to exit.")
    try:
        while True:
            cmd = input("agent> ")
            if not cmd:
                continue
            # exit shortcuts
            if cmd.strip().lower() in ("exit", "quit", "q"):
                print("Goodbye.")
                break
            try:
                process_command(cmd)
            except Exception as e:
                print("Error processing command:", e)
    except KeyboardInterrupt:
        print("\nInterrupted. Exiting.")


if __name__ == "__main__":
    main()
