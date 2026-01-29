# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**h** is the web application that serves the https://hypothes.is/ website and the web annotations API. It's built on the Pyramid web framework (Python) with a Preact-based frontend.

## Development Commands

### Setup
```bash
make services    # Start Docker services (PostgreSQL, Elasticsearch, RabbitMQ)
make devdata     # Load development data and environment variables
```

### Running the Application
```bash
make dev         # Run the full app (all workers: web, websocket, worker)
make web         # Run just a single web worker process (faster for web-only changes)
```
The app runs at http://localhost:5000 by default.

### Python Development
```bash
make test                    # Run unit tests
make coverage                # Run tests with coverage report
make functests               # Run functional tests
make lint                    # Lint code with ruff
make fix                     # Auto-fix lint violations
make noqa                    # Add noqa comments to suppress lint violations
make typecheck               # Type check with mypy
make format                  # Format code with ruff
make checkformatting         # Check code formatting
make sure                    # Run all checks (formatting, linting, typecheck, tests)
make shell                   # Launch Python shell with app context
make sql                     # Connect to dev database with psql
```

### Frontend Development
```bash
yarn install                 # Install frontend dependencies
yarn build                   # Build frontend assets (JS, CSS, fonts, images)
yarn test                    # Run frontend tests (Vitest + Playwright)
yarn lint                    # Lint frontend code
yarn format                  # Format frontend code
yarn typecheck               # Type check TypeScript
```

### Database
```bash
make db                      # Initialize DB and run migrations
make db args="upgrade head"  # Run migrations to latest
make db args="downgrade -1"  # Downgrade one revision
```

### Running Specific Tests

**Python unit tests:**
```bash
tox -qe dev --run-command 'python -m pytest tests/unit/h/path/to/test_file.py -v'
```

**Python single test:**
```bash
tox -qe dev --run-command 'python -m pytest tests/unit/h/path/to/test_file.py::test_function_name -v'
```

**Frontend tests:**
```bash
yarn test                    # Run all frontend tests
yarn test -- --reporter=verbose  # More verbose output
```

### Dependency Management
```bash
make requirements            # Compile requirements from *.in files
make requirements --always-make args='--upgrade-package <PACKAGE>'  # Upgrade a package
```

## Architecture Overview

### Backend Structure (Python/Pyramid)

**Application Factory** (`h/app.py`): The main WSGI application factory using Pyramid's `includeme` pattern. Key components:
- Database: `h.db` (SQLAlchemy with pyramid_tm for transaction management)
- Security: `h.security` (authentication/authorization)
- Services: `h.services` (business logic layer)
- Views: `h.views` (view controllers)
- Routes: `h.routes` (URL routing configuration)

**Models** (`h/models/`): SQLAlchemy ORM classes. Import from `h.models` (not individual modules) to avoid circular imports. Key models:
- `Annotation` - The core annotation entity
- `User` - User accounts
- `Group` - Annotation groups
- `Document` - Documents that are annotated

**Services** (`h/services/`): Business logic layer. Services are registered with `pyramid_services` and accessed via `request.find_service()`.

**Security** (`h/security/`): Authentication (OAuth, cookies) and authorization (ACLs, permissions).

**Search** (`h/search/`): Elasticsearch integration for annotation search.

**Realtime** (`h/realtime.py`): WebSocket support for real-time updates.

**Tasks** (`h/tasks/`): Celery background tasks.

### Frontend Structure

**Location**: `h/static/scripts/`

**Build System**:
- Rollup for JavaScript/TypeScript bundling (`rollup.config.js`)
- Gulp for asset pipeline (`gulpfile.js`)
- Vitest for testing with Playwright browser provider

**Key Technologies**:
- Preact (React alternative)
- TypeScript
- Tailwind CSS (for forms)
- Sass (for legacy styles)

### Testing Structure

**Unit Tests** (`tests/unit/`): Fast, isolated tests with heavy mocking.
- Database tests use a test DB and factories (see `tests/unit/h/conftest.py`)
- Run with: `make test`

**Functional Tests** (`tests/functional/`): Integration tests against the full app.
- Run with: `make functests`

**Frontend Tests**: Located alongside source files as `*-test.js` files.
- Uses Vitest with Playwright for browser-based testing
- Run with: `yarn test`

### Configuration

**Environment Variables**: Key settings in `h/config.py`:
- `DATABASE_URL` - PostgreSQL connection
- `ELASTICSEARCH_URL` - Elasticsearch connection
- `BROKER_URL` - RabbitMQ for Celery
- `SECRET_KEY` - App secret key
- `AUTHORITY` - Default authority (e.g., "localhost")

**Development Config**: `conf/development.ini`

### Database Migrations

Uses Alembic for migrations. Configuration in `conf/alembic.ini`.
```bash
alembic revision --autogenerate -m "description"  # Create migration
alembic upgrade head                               # Run migrations
alembic downgrade -1                               # Rollback one
```

## Code Style & Linting

**Python**:
- Ruff for linting and formatting
- mypy for type checking
- Target Python version: 3.11
- 100% test coverage required

**Frontend**:
- ESLint with hypothesis config
- Prettier for formatting
- TypeScript strict mode

## Decision Graph Workflow

**THIS IS MANDATORY. Log decisions IN REAL-TIME, not retroactively.**

### The Core Rule

```
BEFORE you do something -> Log what you're ABOUT to do
AFTER it succeeds/fails -> Log the outcome
CONNECT immediately -> Link every node to its parent
AUDIT regularly -> Check for missing connections
```

### Behavioral Triggers - MUST LOG WHEN:

| Trigger | Log Type | Example |
|---------|----------|---------|
| User asks for a new feature | `goal` **with -p** | "Add dark mode" |
| Choosing between approaches | `decision` | "Choose state management" |
| About to write/edit code | `action` | "Implementing Redux store" |
| Something worked or failed | `outcome` | "Redux integration successful" |
| Notice something interesting | `observation` | "Existing code uses hooks" |

### Quick Commands

```bash
deciduous add goal "Title" -c 90 -p "User's original request"
deciduous add action "Title" -c 85
deciduous link FROM TO -r "reason"  # DO THIS IMMEDIATELY!
deciduous serve   # View live (auto-refreshes every 30s)
deciduous sync    # Export for static hosting
```

### CRITICAL: Capture VERBATIM User Prompts

**Prompts must be the EXACT user message, not a summary.**

```bash
# Use --prompt-stdin for multi-line prompts
deciduous add goal "Add auth" -c 90 --prompt-stdin << 'EOF'
I need to add user authentication to the app. Users should be able to sign up
with email/password, and we need OAuth support for Google and GitHub.
EOF
```

### CRITICAL: Maintain Connections

| When you create... | IMMEDIATELY link to... |
|-------------------|------------------------|
| `outcome` | The action/goal it resolves |
| `action` | The goal/decision that spawned it |
| `option` | Its parent decision |
| `observation` | Related goal/action |
| `revisit` | The decision/outcome being reconsidered |

**Root `goal` nodes are the ONLY valid orphans.**

### CRITICAL: Link Commits to Actions/Outcomes

```bash
git commit -m "feat: add auth"
deciduous add action "Implemented auth" -c 90 --commit HEAD
deciduous link <goal_id> <action_id> -r "Implementation"
```

### Session Start Checklist

```bash
deciduous check-update    # Update needed? Run 'deciduous update' if yes
deciduous nodes           # What decisions exist?
deciduous edges           # How are they connected? Any gaps?
git status                # Current state
```
