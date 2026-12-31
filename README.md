# Smart E-commerce Customer Support Agent (LangGraph)

[![CI](https://github.com/nhatnguyen0503/ai-ecommerce-langgraph/actions/workflows/ci.yml/badge.svg)](https://github.com/nhatnguyen0503/ai-ecommerce-langgraph/actions/workflows/ci.yml)

**Live demo:** https://ecommerce-frontend-79bf.onrender.com

| Account | Role | Try |
|---|---|---|
| `aino@example.fi` | customer | "Where is my order FI-10234?", "Cancel order FI-10239" |
| `liisa@example.fi` | customer | "I want to return order FI-10236, it doesn't fit" (over 100 EUR, needs an admin) |
| `mikko@example.fi` | customer | "I want to return order FI-10235" (outside the 14-day window) |
| `admin@example.fi` | admin | Admin dashboard: approve or reject returns |

Password for all demo accounts: `nordic_cart_demo_2027`. The demo runs on free tiers
(Render, Neon): the first request after a quiet period can take 30–60 seconds while the
servers wake up. The demo data is shared by everyone who tries it.

A customer-support chatbot that actually looks up orders in a database, applies
Finland's 14-day consumer return window, and -- for refunds over 100 EUR --
pauses itself with LangGraph's **human-in-the-loop** interrupt until an admin
approves or rejects the request from a small dashboard. Once decided, the
agent resumes on its own, creates the Posti return label and tells the customer.

- Backend: **Python 3.12, FastAPI, SQLAlchemy 2.0, LangGraph, Groq (via langchain-groq)**
- Data: **PostgreSQL 17** (Docker Compose) with **Alembic** migrations; SQLite also works for a quick run
- Frontend: **React 18 + TypeScript + Vite**, Redux Toolkit / RTK Query, React Router
- Tooling: **uv**, ruff, mypy, pytest (backend) · ESLint, Vitest, React Testing Library, MSW (frontend)
- DevOps: **Docker** (multi-stage images, docker compose), **GitHub Actions** (CI, images on ghcr.io)

> **Repository status -- work in progress**
>
> - `backend/app/` is the production-style rebuild: typed settings, router -> service -> repository,
>   PostgreSQL + Alembic, JWT login, and the LangGraph support agent with human-in-the-loop
>   (cancel confirmation, admin approval of large returns), streaming chat, tracing and an
>   evaluation suite. 258 backend tests + 23 frontend tests.
> - `backend/app_reference/` is the original prototype, kept only as a reference. The app no longer uses it.

## System overview

```mermaid
flowchart LR
    Browser["Browser<br/>React + TypeScript"]
    subgraph Docker["docker compose"]
        Nginx["nginx<br/>static files + /api proxy"]
        API["FastAPI backend<br/>auth, orders, LangGraph agent"]
        DB[("PostgreSQL 17<br/>data + graph checkpoints")]
    end
    LLM["Groq LLM"]

    Browser -->|"/ (SPA)"| Nginx
    Browser -->|"/api/* (JWT, chat as SSE)"| Nginx
    Nginx -->|BACKEND_URL| API
    API --> DB
    API --> LLM
```

```mermaid
flowchart LR
    PR["Pull request"] --> CI["GitHub Actions<br/>lint, types, tests, migrations, docker build"]
    CI -->|"merge to main"| Publish["Push images to ghcr.io<br/>tag = commit SHA"]
    Publish -->|"deploy hook, image :sha"| Deploy["Render<br/>backend + frontend, Neon Postgres"]
```

## How the human-in-the-loop flow works

The support agent is a LangGraph graph that stops in two places and waits for a person:

- **The customer confirms a cancellation.** The graph asks "Cancel order FI-10239?" and pauses
  (`interrupt()`). The chat shows Yes/No buttons, and `POST /chat/{thread_id}/confirm` resumes it.
- **An admin approves a large return** (over 100 EUR). The customer is told the request is under
  review. The admin approves or rejects it on the dashboard; the graph resumes and creates the
  Posti return label.

The paused state is saved by a PostgreSQL checkpointer, so a pause can last for days and
survives backend restarts. Graph, state and design decisions: [docs/refund-graph.md](docs/refund-graph.md).
Order and refund rules: [docs/order-lifecycle.md](docs/order-lifecycle.md).

The 100 EUR ceiling and the 14-day window are both configurable in
`backend/.env` (`AUTO_APPROVE_REFUND_CEILING_EUR`, `RETURN_WINDOW_DAYS`).

## Architecture (`backend/app`)

```
HTTP request
  -> routers/orders.py                 receives the request, calls the service
  -> services/order_service.py         business flow: normalizes the order id, runs the
       |                               14-day check, raises OrderNotFoundError
       +-> agent/business.py           pure rule: is the order still returnable?
  -> repositories/order_repository.py  database access (SQLAlchemy 2.0 select)
  -> PostgreSQL
```

Login and access control:

```
POST /auth/login
  -> routers/auth.py                   OAuth2 password form, rate limited per client
  -> services/auth_service.py          verifies the Argon2 hash, issues a JWT
  -> repositories/user_repository.py

Protected endpoints
  -> dependencies.py                   decodes the JWT -> CurrentUser / AdminUser
  -> order endpoints                   admin sees every order; a customer only their own (else 404)
```

- `dependencies.py` wires the layers per request with FastAPI `Depends` (session -> repository -> service).
- `errors.py` / `main.py` turn domain errors into one JSON error shape (`detail`, `request_id`) in one place.
- The decisions (order lookup, 14-day window, 100 EUR ceiling) are plain Python and fully tested.
  The LangGraph agent will call `OrderService` directly as its tools; the LLM only reads the
  customer's message and writes the reply.

## Project layout

```
docker-compose.yml            db + backend + nginx frontend
SECURITY.md                   security checklist and known gaps
.github/
  workflows/ci.yml            CI: lint, types, tests, migrations, Docker build, image publish
  pull_request_template.md
backend/
  Dockerfile                  multi-stage image (uv), runs migrations then uvicorn
  app/
    routers/                  HTTP endpoints (auth, orders)
    services/                 business flow (AuthService, OrderService)
    repositories/             database access (OrderRepository, UserRepository)
    agent/business.py         pure business rules (14-day return window)
    security.py               password hashing (Argon2) and JWT
    dependencies.py           per-request wiring, current user and admin checks
    rate_limit.py             login rate limiter
    create_user.py            CLI to create accounts in production
    models.py, schemas.py, database.py, config.py, seed.py, main.py
  app_reference/              original prototype (LangGraph chat + admin approval flow)
  alembic/                    database migrations
  tests/                      unit and API tests (pytest)
  pyproject.toml, uv.lock     dependencies managed by uv
frontend/
  Dockerfile                  builds the app, serves it with nginx
  default.conf.template       nginx config (BACKEND_URL is filled in at start)
  src/
    components/               ChatWidget, AdminDashboard, OrdersTable
    features/                 auth (Redux slice, RequireAuth, RequireAdmin) and chat state
    pages/                    LoginPage, NotFound
    services/                 backendApi (RTK Query), chatStream (reads the SSE chat stream)
    store.ts                  Redux store
    test/                     test setup, MSW mock server, render helpers
```

## API (current rebuild)

| Method | Path | Access | What it does |
| --- | --- | --- | --- |
| GET | `/health` | public | Health check |
| POST | `/auth/login` | public (rate limited) | OAuth2 password form → JWT access token |
| GET | `/auth/me` | logged in | The current user (`id`, `email`, `role`) |
| GET | `/orders` | admin | List all orders |
| GET | `/orders/{order_id}` | admin or order owner | One order; the id is case-insensitive (`fi-10234` works) |
| GET | `/orders/{order_id}/return-eligibility` | admin or order owner | Is the order inside the 14-day return window? |
| POST | `/chat` | customer | Send a chat message; without `thread_id` a new conversation starts |
| POST | `/chat/stream` | customer | The same, streamed as server-sent events (steps, reply tokens, result) |
| POST | `/chat/{thread_id}/confirm` | customer | Answer the cancel question (yes/no) |
| GET | `/admin/returns` | admin | Return requests waiting for a decision |
| POST | `/admin/returns/{id}/decision` | admin | Approve or reject; the customer's conversation continues |

Errors use one shape: `{"detail": ..., "request_id": ...}`. A customer asking for someone
else's order gets the same `404` as for a missing order.

## Quick start with Docker

The whole app (PostgreSQL, FastAPI backend, React frontend behind nginx) runs with one command.
You only need [Docker Desktop](https://www.docker.com/products/docker-desktop/) — no Python or Node.

### 1. Create the env files

```bash
cp backend/.env.example backend/.env
cp backend/.env.docker.example backend/.env.docker
```

Then edit them — these values are required:

- `POSTGRES_PASSWORD` (in `backend/.env`) — password for the database user.
- `JWT_SECRET_KEY` (in `backend/.env`) — signs login tokens. Generate one with
  `openssl rand -hex 32`.
- `SEED_DEMO_PASSWORD` (in `backend/.env`) — password for the demo accounts created
  on first start (dev only, never used when `APP_ENV=prod`).
- `DATABASE_URL` (in `backend/.env.docker`) — same user, password and database name as
  in `backend/.env`. The host must be `db`: inside Docker, containers reach each other
  by their compose service name, and `localhost` would point to the backend container itself.

Both files are git-ignored. Never commit real secrets.

### 2. Start everything

```bash
docker compose up --build -d
docker compose ps        # db and backend should show "(healthy)"
```

On startup the backend waits for PostgreSQL to be healthy, applies all database
migrations (`alembic upgrade head`), then seeds sample orders and demo users.
The first build takes a few minutes; later builds reuse cached layers.

### 3. Open the app

Open <http://localhost:3000> and log in on the **Admin dashboard** tab with:

- email: `admin@example.fi`
- password: the `SEED_DEMO_PASSWORD` you set in `backend/.env`

The orders table loads from the API through nginx (`/api/...`).

nginx forwards `/api/...` to the address in `BACKEND_URL` (default `http://backend:8000`,
the backend service in docker compose). It is read when the container starts, so the same
frontend image can run elsewhere with `-e BACKEND_URL=https://<your-backend-host>`.

Customer demo accounts use the order emails, e.g. `aino@example.fi`.

### Useful commands

```bash
docker compose logs -f backend   # follow backend logs
docker compose down              # stop and remove containers (data is kept)
docker compose up --build -d     # rebuild after code changes
```

> ⚠️ `docker compose down -v` also deletes the `pgdata` volume, i.e. **all database data**.

### Creating users in production

Demo users are only seeded in development. With `APP_ENV=prod`, create accounts with the
built-in command (the password is asked twice and never shown or passed as an argument):

```bash
docker compose exec backend python -m app.create_user --email admin@your-shop.fi --role admin
```

Roles: `admin` or `customer` (default). Passwords must be 12–128 characters.

### Current limitations

- Swagger UI (`/docs`) is not reachable: the backend does not publish a port, only nginx
  talks to it on the internal Docker network. Run the backend without Docker to use `/docs`.
- The live demo uses free tiers: the services sleep when idle, so the first request can be slow.

## Running it without Docker (development)

Prerequisites: [Docker Desktop](https://www.docker.com/products/docker-desktop/),
[uv](https://docs.astral.sh/uv/), and Node.js for the frontend.

### 1. Database

From the repository root:

```bash
cp backend/.env.example backend/.env
# Edit backend/.env: set POSTGRES_PASSWORD, use the same password in DATABASE_URL,
# and paste your GROQ_API_KEY.
docker compose up -d db
docker compose ps        # wait until STATUS shows "healthy"
```

No Docker? Set `DATABASE_URL=sqlite:///./ecommerce.db` in `backend/.env` and skip this step.

### 2. Backend

```bash
cd backend
uv sync                          # install dependencies from uv.lock
uv run alembic upgrade head      # create the tables
uv run uvicorn app.main:app --reload
```

On first startup the app seeds 7 sample Finnish orders (`FI-10234` .. `FI-10240`)
covering every case: a cheap auto-approved return, an expensive one that needs admin
approval, an order past the 14-day window, and one that hasn't been delivered yet.
See `backend/app/seed.py` for the exact numbers.

Demo users are created on the first startup only. If you change `SEED_DEMO_PASSWORD` later,
existing users keep their old password; create another one with `uv run python -m app.create_user`.
To put the demo orders back to their starting state (fresh dates, no returns or chats):
`uv run python -m app.reset_demo` (dry run), then `uv run python -m app.reset_demo --yes`.

API docs are served at `http://localhost:8000/docs`.

### 3. Tests

```bash
cd backend
uv run pytest
```

Tests use in-memory SQLite and FastAPI `dependency_overrides`, so they need no Docker.

### 4. Frontend and the full chat loop

With the backend from step 2 running:

```bash
cd frontend
npm install
cp .env.example .env        # the API on :8000
npm run dev
```

Open `http://localhost:5173` and log in. Demo users use your `SEED_DEMO_PASSWORD`; each customer
sees only their own orders (see `backend/app/seed.py`).

1. As `aino@example.fi`: `Where is my order FI-10234?` -- the chat shows each step
   ("Looking up your order...") and then the reply as it is written.
2. As `aino@example.fi`: `Cancel order FI-10239` -- the agent asks first; answer with the Yes/No buttons.
3. As `liisa@example.fi`: `I want to return order FI-10236, it doesn't fit.` -- 219 EUR is above
   the 100 EUR ceiling, so the return waits for an admin.
4. As `admin@example.fi`: open **Admin dashboard** and click **Approve**. The dashboard shows what
   the customer was told, including the Posti return code.
5. As `mikko@example.fi`: `I want to return order FI-10235` -- delivered 18 days ago, so the
   14-day window rejects it.

## Development workflow

- Every change goes through a branch and a pull request; `main` is protected and needs all
  four CI checks (backend, migrations, frontend, docker) to pass.
- Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/)
  (`feat:`, `fix:`, `docs:`, `ci:` ...); pull requests are squash-merged.
- After a merge to `main`, CI publishes both images to GitHub Container Registry,
  tagged with the commit SHA and `latest`.

Checks to run before opening a pull request:

```bash
# backend
cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
# frontend
cd frontend && npm run lint && npm run typecheck && npm run test:run && npm run build
```
### 5. Hand-written agent (no framework)

A minimal tool-calling agent lives in `backend/app/agent/` (tools, loop, error handling).
See [docs/agent-from-scratch.md](docs/agent-from-scratch.md) for how it works and how it
maps to LangGraph. Chat with it as a seeded customer (needs `GROQ_API_KEY` and the database):

```bash
cd backend
uv run python -m scripts.chat                          # as aino@example.fi
uv run python -m scripts.chat --email liisa@example.fi
```

Commands inside the chat: `/history`, `/reset`, `/quit`.

The agent can also change the delivery address of an order that has not reached the Posti
pickup point yet (try `FI-10239` as Aino; `FI-10240` is already at the pickup point). Before
any change, the chat asks you to confirm with `y`/`n`; every change is recorded in the
`order_events` table.

### 6. Support graph (LangGraph, human-in-the-loop)

The agent routes each message by intent. Refunds over 100 EUR pause the graph until an admin
decides; cancellations pause until the customer confirms. Approved returns get a Posti return
code, and money moves only when the parcel reaches the warehouse. The state survives a
restart. The graph is served over HTTP (`POST /chat`, `/chat/{thread_id}/confirm`, and admin
`/admin/returns`), with each conversation bound to the logged-in customer.

- [docs/refund-graph.md](docs/refund-graph.md): the graph, design decisions, how to run the demo
- [docs/order-lifecycle.md](docs/order-lifecycle.md): order and return statuses, refund rules
- [docs/observability.md](docs/observability.md): LangSmith tracing, debugging with traces, privacy
- [docs/evaluation.md](docs/evaluation.md): 20 evaluation cases with the real LLM, scores before and after fixes

## Notes / what's mocked vs. real

- **Orders**: seeded into the database by `seed.py`. In production this would be a
  call into the existing Laravel order API -- only `OrderRepository` would change.
- **Email**: mocked in the prototype (logged and stored in a `sent_emails` table).
- **Auth**: JWT login, Argon2 password hashing, admin vs. order-owner access, login rate
  limiting. See [SECURITY.md](SECURITY.md) for the full checklist and known gaps.
- **LLM**: Groq (`GROQ_MODEL` in `.env`, default `llama-3.3-70b-versatile`; check
  [console.groq.com](https://console.groq.com) for the current model catalog). It is used
  only to read the customer's intent and phrase the reply; all business decisions are
  deterministic Python.
