import os
import asyncio
from typing import Optional

# Force in-memory DB backend by default for easy local testing
os.environ.setdefault("DB_MODE", "memory")

# Ensure .env variables are loaded if present
from dotenv import load_dotenv
load_dotenv()

from backend.agent import handle_chat


def print_banner():
    print("\nCampus Admin Agent CLI (memory-backed)\n" + "-" * 40)
    print("Type questions like: 'add a student with name Ali in Computer Science'")
    print("Other examples: 'list students', 'get student S123', 'total students'")
    print("Type 'exit' to quit.\n")


async def chat_loop(session_id: Optional[str] = None):
    session_id = session_id or "cli-session"
    print_banner()
    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting.")
            break
        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit"}:
            print("Goodbye!")
            break

        # Get async generator from agent
        try:
            stream = await handle_chat(session_id=session_id, message=user_input)
        except Exception as e:
            print(f"Agent error: {e}")
            continue

        print("Agent:", end=" ", flush=True)
        try:
            async for sse_line in stream:
                # Each line is like: 'data: {json}\n\n'
                if not sse_line.startswith("data: "):
                    continue
                payload = sse_line[len("data: ") :].strip()
                # We only care about token events for streaming
                try:
                    import json as _json
                    data = _json.loads(payload)
                except Exception:
                    # Fallback: print raw
                    print(payload, end="", flush=True)
                    continue
                token = data.get("token")
                if token:
                    print(token, end="", flush=True)
                if data.get("event") == "done":
                    break
        finally:
            print()  # newline after response


if __name__ == "__main__":
    asyncio.run(chat_loop())
