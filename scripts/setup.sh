#!/usr/bin/env bash
# Quick setup for sspi-backend: from a fresh clone to a working install.
#
#   scripts/setup.sh              Python environment, .env, PostgreSQL, tables, a test query
#   scripts/setup.sh --demo       the same, then download BIODIV's three UN datasets and score BIODIV (needs internet)
#   scripts/setup.sh --no-docker  never start Docker; use the PostgreSQL that DATABASE_URL points at
#
# Safe to run again: every step reuses what is already there, and nothing is ever deleted.
# macOS and Linux. On Windows, run it inside WSL or follow docs/setup.md by hand.
set -euo pipefail

DEMO=0
USE_DOCKER=1
for arg in "$@"; do
  case "$arg" in
    --demo) DEMO=1 ;;
    --no-docker) USE_DOCKER=0 ;;
    -h | --help) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $arg (try --help)" >&2; exit 2 ;;
  esac
done

cd "$(dirname "$0")/.."
step() { printf '\n==> %s\n' "$1"; }
fail() { printf '\nSetup stopped: %s\n' "$1" >&2; exit 1; }

step "1/5 Python 3.12 or newer"
PYTHON="${PYTHON:-}"
if [ -z "$PYTHON" ]; then
  for candidate in python3.14 python3.13 python3.12 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
      PYTHON="$candidate"
      break
    fi
  done
fi
[ -n "$PYTHON" ] || fail "no Python 3.12 or newer found (3.11 rounds sums differently and breaks exact parity). Install one from https://www.python.org/downloads/ or set PYTHON=/path/to/python3.x"
echo "using $("$PYTHON" --version) at $(command -v "$PYTHON")"

step "2/5 Virtual environment (.venv) and the sspi package"
if [ -x .venv/bin/python ] && ! .venv/bin/python -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
  fail ".venv uses $(.venv/bin/python --version 2>&1), but sspi needs Python 3.12 or newer.
Move it aside and rerun this script, which builds a new one with $("$PYTHON" --version):
  mv .venv .venv-old && scripts/setup.sh"
elif [ -x .venv/bin/python ]; then
  echo ".venv exists ($(.venv/bin/python --version)); reusing it"
else
  "$PYTHON" -m venv .venv
  echo "created .venv"
fi
.venv/bin/python -m pip install --quiet --disable-pip-version-check -e ".[dev]"
echo "installed sspi and its dependencies into .venv"

step "3/5 Database settings (.env)"
if [ -n "${DATABASE_URL:-}" ]; then
  echo "using DATABASE_URL from your environment"
elif [ -f .env ]; then
  echo ".env exists; keeping it"
else
  cp .env.example .env
  echo "created .env from .env.example (the Docker database: user sspi, password sspi, database sspi)"
fi

can_connect() {
  .venv/bin/python - <<'PY' >/dev/null 2>&1
from sqlalchemy import create_engine, text
from sspi.config import load_settings
with create_engine(load_settings().database_url).connect() as connection:
    connection.execute(text("select 1"))
PY
}

step "4/5 PostgreSQL"
if can_connect; then
  echo "the database in DATABASE_URL is reachable"
elif [ "$USE_DOCKER" = 1 ] && command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  echo "starting PostgreSQL 16 in Docker (docker compose up -d postgres)"
  docker compose up -d postgres ||
    fail "Docker could not start PostgreSQL. If another PostgreSQL already uses port 5432, stop it, or run
  SSPI_DB_PORT=5433 docker compose up -d postgres
and set DATABASE_URL=postgresql+psycopg://sspi:sspi@localhost:5433/sspi in .env, then rerun this script."
  for _ in $(seq 1 30); do
    can_connect && break
    sleep 2
  done
  can_connect || fail "PostgreSQL in Docker did not accept connections within a minute. See: docker compose logs postgres"
  echo "PostgreSQL is running in Docker"
else
  fail "cannot reach the database in DATABASE_URL, and Docker is not available to start one.
Either start Docker Desktop and rerun this script, or install PostgreSQL yourself and put its URL in .env
(docs/setup.md, steps 3 and 4)."
fi

step "5/5 Tables and a test query"
.venv/bin/alembic upgrade head
.venv/bin/python - <<'PY'
from sspi import SSPI

with SSPI() as sspi:
    rows = len(sspi.query(indicators=["BIODIV"]))
print(f"connected; BIODIV has {rows} stored scores" + ("" if rows else " (a new database is empty: run with --demo, or see the README)"))
PY

if [ "$DEMO" = 1 ]; then
  step "Demo: ingest BIODIV's datasets from the UN SDG API and score BIODIV"
  .venv/bin/python - <<'PY'
from sspi import SSPI

with SSPI() as sspi:
    print(sspi.ingest(["UNSDG_MARINE", "UNSDG_TERRST", "UNSDG_FRSHWT"]).counts)
    run = sspi.run("BIODIV")
    print(f"BIODIV: {len(run.observed_scores)} observed and {len(run.imputed_scores)} imputed scores written")
    print(sspi.query(indicators=["BIODIV"], countries=["MYS", "AUT"], years=(2021, 2023)))
PY
fi

cat <<'TXT'

Setup complete. Next:
  source .venv/bin/activate         # use the environment in this shell
  python -m pytest -q               # unit and golden tests (no database needed)
  python                            # then: from sspi import SSPI; sspi = SSPI()

Read next: README.md, docs/researcher-guide.md, CONTRIBUTING.md
TXT
