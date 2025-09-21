# Campus Admin Agent

An AI-powered campus administration assistant with a modern chat UI, built with FastAPI (backend) and Next.js (frontend). It integrates LLM orchestration, student management, FAQs, notifications, and session-based chat history. Authentication uses JWT with bcrypt password hashing. Data storage supports MongoDB (primary) with a SQLite fallback for local/dev.

## Features

- **Chat Assistant**: Streaming and non-streaming chat with session history and titles.
- **Student Management**: Create, read, update, delete students; analytics.
- **FAQs & Notifications**: Quick endpoints for cafeteria/library/events and mock email notifications.
- **Authentication (JWT)**: Signup/login endpoints, protected routes, password hashing with bcrypt.
- **Session Management**: Create new sessions, list sessions, view and delete session threads, rename session titles.
- **MongoDB or SQLite**: Motor/MongoDB by default; SQLite adapter for local development.

## Tech Stack

- **Backend**: FastAPI, Uvicorn, python-jose, passlib[bcrypt], motor, aiosqlite
- **Frontend**: Next.js/React, TailwindCSS (utility classes in the code)
- **LLM/Agent**: LangChain/Graph (see `backend/agent.py`) and related tooling

## Project Structure

```
backend/
  main.py                # FastAPI app, routes, CORS, auth
  db.py                  # Mongo/SQLite adapters, collections
  agent.py               # Chat agent orchestration
  tools.py               # Student tools and helpers (referenced by routes)
  models.py              # Pydantic models for requests
  requirements.txt       # Python dependencies
  .env                   # Optional backend-specific env overrides
frontend/
  pages/index.js         # Chat UI (requires JWT)
  pages/login.js         # Login/Signup UI (creates/stores JWT)
  components/            # UI components (ChatMessage, ChatInput, etc.)
  styles/globals.css     # Global styles
.env                      # Root env (preferred)
README.md                 # This file
```

## Prerequisites

- Node.js 18+
- Python 3.11+
- MongoDB 4.4+ (cloud or local) — or use SQLite fallback for local testing

## Environment Configuration

Create a root `.env` (preferred) or `backend/.env` with:

```
# Database
DB_DRIVER=mongodb
DB_NAME=campus_db
MONGODB_URI=mongodb+srv://<user>:<pass>@<cluster>/<db>?retryWrites=true&w=majority

# JWT
JWT_SECRET=change_this_to_a_strong_secret
JWT_ALGO=HS256
JWT_EXPIRE_MINUTES=1440

# Optional SQLite fallback
# SQLITE_PATH=_data.sqlite
```

Notes:
- If `DB_DRIVER=mongodb` and `MONGODB_URI` is set, MongoDB is used. Otherwise, the app falls back to SQLite.
- Do not commit secrets. Use local `.env` files or environment variables.

## Backend Setup & Run

From project root:

```
# Create & activate a virtual environment (Windows PowerShell)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install dependencies
pip install -r backend/requirements.txt

# Run FastAPI
uvicorn backend.main:app --reload --port 8000
```

You should see logs like:
```
INFO:backend.db:DB_DRIVER: mongodb
INFO:backend.db:DB_NAME: campus_db
INFO:backend.db:MONGODB_URI: <redacted>
```

Open the API docs at: http://127.0.0.1:8000/docs

## Frontend Setup & Run

From `frontend/`:

```
# If you need to set a custom backend URL, create .env.local
# echo NEXT_PUBLIC_API_BASE=http://127.0.0.1:8000 > .env.local

npm install
npm run dev
```

Visit the UI: http://localhost:3000

## Authentication Flow (JWT)

- `POST /auth/signup` with `{ email, password, name? }`
- `POST /auth/login` with `{ email, password }`
- On success, the frontend stores `access_token` in `localStorage.token` and redirects to `/`.
- All protected endpoints require `Authorization: Bearer <token>`.

## API Overview (Protected unless noted)

- `GET /health` — health check (not protected)
- Chat
  - `POST /chat` — non-streaming chat
  - `POST /chat/stream` — streaming chat (SSE)
- Sessions
  - `GET /sessions` — list sessions with last activity and optional title
  - `GET /sessions/{session_id}/messages` — get conversation messages
  - `POST /sessions/new` — create new chat session
  - `POST /sessions/{session_id}/title` — set chat title
  - `DELETE /sessions/{session_id}` — delete entire session thread
- Students
  - `POST /students` — create student
  - `GET /students` — list students
  - `GET /students/{student_id}` — get one
  - `PUT /students/{student_id}` — update one
  - `DELETE /students/{student_id}` — delete one
- Analytics
  - `GET /analytics` — totals, by department, recent onboarded, last 7 days active
- FAQs
  - `GET /faq/cafeteria`, `GET /faq/library`, `GET /faq/events`
- Notifications (mock)
  - `POST /notify/email` — mock email send record

## Testing the App End-to-End

1. **Start Backend**
   - Ensure `.env` is configured
   - Activate venv, `pip install -r backend/requirements.txt`
   - `uvicorn backend.main:app --reload --port 8000`

2. **Start Frontend**
   - `npm install` then `npm run dev` in `frontend/`
   - Visit `http://localhost:3000/login`

3. **Auth**
   - Sign Up with an email/password.
   - On success, you should be redirected to `/` and `localStorage.token` should be set.
   - Alternatively, Login if the user already exists.

4. **Chat**
   - Click “New Chat” to create a session.
   - Send a message; observe streaming assistant responses.
   - The first user message auto-creates a title.
   - History: click a previous thread to load; rename via ✎; delete via 🗑.

5. **Students via Chat**
   - Try: “add student John Smith in Computer Science email john@uni.edu id S1001”
   - Try: “get student S1001”
   - Try: “update student S1001 email to john.alt@uni.edu”
   - Try: “list all” → the UI will show a table of students.

6. **Students via REST (Postman/curl)**
   - Obtain a token from `/auth/login`.
   - `GET /students` with `Authorization: Bearer <token>`.
   - `POST /students` JSON: `{ "student_id":"S1002","name":"Jane","department":"Math","email":"jane@uni.edu" }`

7. **Analytics**
   - `GET /analytics` to see counts by department and recent activity.

8. **FAQs & Notifications**
   - `GET /faq/cafeteria`, `GET /faq/library`, `GET /faq/events`
   - `POST /notify/email` with `{ student_id, message }` (records a notification event)

## Postman Collection

- See `backend/postman_collection.json`. Import it into Postman and set a collection variable `token` if desired.

## Troubleshooting

- **No module named 'jose'**: Ensure venv is active and run `pip install -r backend/requirements.txt`.
- **401 Unauthorized**: Make sure the frontend sends `Authorization: Bearer <token>`. Check `localStorage.token` in the browser.
- **Mongo Connection Issues**: Validate `MONGODB_URI` and network access. For local dev, you can switch to SQLite by removing `MONGODB_URI` or setting `DB_DRIVER=sqlite`.
- **CORS**: The backend allows `http://localhost:3000` and `http://127.0.0.1:3000`. Adjust in `backend/main.py` if needed.
- **SSE blocked**: Some proxies/browsers may buffer SSE. Use Chrome/Edge locally and ensure no corporate proxies are interfering.

## Security Notes

- Use a strong `JWT_SECRET` in production.
- Store secrets outside of source control.
- Consider HTTPS for both frontend and backend in production.
- Implement token expiration and refresh if needed.

## Roadmap Ideas

- Role-based access control (admins vs users)
- Token refresh/expiration enforcement
- Better email/SMS integrations
- Export chat or student data
- UI polish: toasts, modals for delete confirmation, pagination

---

If you have any issues or feature requests, please open an issue or let the maintainer know.
