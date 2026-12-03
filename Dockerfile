# Library image: FastAPI backend + the built Vue frontend.
# The same image serves both the `api` and `worker` services; docker-compose
# overrides the command for the worker.

# --- Frontend stage: build the Vue SPA ---
FROM node:26-slim@sha256:4ebb5ace66f15a24c14c492e01a8beeed4fddf970a856109f5126e703e5fe503 AS frontend

WORKDIR /frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
# `npm run build` type-checks (vue-tsc) and builds (vite) into dist/.
RUN npm run build

# --- Build stage: install dependencies and the project with uv ---
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim@sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

WORKDIR /app

# Install third-party dependencies first for better layer caching.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project --no-dev

# Then install the project itself.
COPY pyproject.toml uv.lock README.md alembic.ini ./
COPY migrations/ migrations/
# src/ includes the runtime data files the package reads from beside its code,
# such as the password policy's common-password list
# (src/library/auth/data/common-passwords.txt). compose-smoke asserts that list
# is in the built image with its pinned SHA-256, so keep any .dockerignore rule
# from excluding src/**/data.
COPY src/ src/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev

# One-off operational scripts, runnable in the container as documented modules
# (e.g. `docker compose exec api python -m scripts.backfill_ask_titles`). Copied
# after the dependency sync so editing a script doesn't bust that cache layer.
COPY scripts/ scripts/

# --- Runtime stage: slim image, non-root user ---
# Pinned to -bookworm (matching the builder stage) so the compiled C-extension
# venv copied from the builder runs against the same Debian/glibc. An unqualified
# python:3.13-slim floats to newer Debian and risks an ABI mismatch.
FROM python:3.13-slim-bookworm@sha256:fcbd8dfc2605ba7c2eca646846c5e892b2931e41f6227985154a596f26ab8ed7

# OCR system dependencies (per OCRmyPDF docs): tesseract + nld/eng tessdata,
# ghostscript (PDF/A output), unpaper (--clean), pngquant (--optimize >= 2).
# OpenCV is the headless build, so no GUI/libGL packages are needed.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tesseract-ocr \
        tesseract-ocr-nld \
        tesseract-ocr-eng \
        ghostscript \
        unpaper \
        pngquant \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --system app && useradd --system --gid app --create-home app \
    && mkdir -p /data && chown app:app /data

COPY --from=builder --chown=app:app /app /app
# The built SPA; served by the API process itself (library.app._mount_spa,
# found via the LIBRARY_FRONTEND_DIST default `frontend/dist` under /app).
COPY --from=frontend --chown=app:app /frontend/dist /app/frontend/dist

# Build metadata for the admin views (see docs/admin.md). GIT_SHA is supplied by
# the CI docker build (`--build-arg GIT_SHA=...`); LIBRARY_GIT_SHA is the env the
# app reads (library.config.Settings.git_sha).
ARG GIT_SHA=""
ENV LIBRARY_GIT_SHA=$GIT_SHA

# Bake the unified CI coverage summary that scripts/coverage_summary.py writes
# into the build context just before `docker build`. It lands at
# /app/coverage-summary.json — the default relative path the backend reads
# (Settings.coverage_summary_path); absent → the admin view reports "unavailable".
# The bracket-glob makes the COPY optional for ad-hoc/local builds that lack the
# file: pairing it with a file that always exists (pyproject.toml) means a
# zero-match on coverage-summar[y].json does not fail the build. CI always writes
# a real summary (or a null-pct placeholder) so the published image ships one.
COPY --chown=app:app pyproject.toml coverage-summar[y].json /app/

# The recorded retrieval-recall baseline, read by `library eval-recall` at
# RECALL_BASELINE_PATH (`Path(__file__).parents[2]` → /app here). Without it the
# command runs but prints no delta against the last recorded run, which is the
# whole point of having recorded one. Same bracket-glob trick as above so a
# checkout with no baseline yet still builds.
COPY --chown=app:app recall-baselin[e].json /app/

# The vendored RapidOCR weights (GH #109), read at run time from
# /app/models/ocr via library.ocr.weights.MODEL_DIR. Without this COPY the
# photo OCR path falls back to downloading them from modelscope.cn on the
# first JPEG/PNG/HEIC after every container recreate — which is the failure
# this replaced, and which no healthcheck saw until a document failed.
# compose-smoke asserts these are present in the running container.
COPY --chown=app:app models/ /app/models/

# The markdown docs the admin Architecture view renders read-only at runtime
# (Settings.docs_dir default `docs` → /app/docs). Top-level *.md only — the
# heavy docs/ subtrees are kept out of the build context by .dockerignore.
COPY --chown=app:app docs/*.md /app/docs/

# The Claude Agent SDK ships a platform-native Claude Code CLI binary inside its
# wheel (ELF here, ~317MB) and shells out to it — that subprocess *is* how the
# subscription LLM backend authenticates, so it has to be executable. Some
# build/copy paths strip the execute bit; restore it rather than discover the
# loss as an opaque "command failed" at query time. The empty-string guard keeps
# the build working if a future SDK release stops bundling the binary.
RUN CLAUDE_BIN="$(find /app/.venv -path '*/claude_agent_sdk/_bundled/claude' -print -quit)" \
    && if [ -n "$CLAUDE_BIN" ]; then chmod +x "$CLAUDE_BIN"; fi

ENV PATH="/app/.venv/bin:$PATH"

USER app
WORKDIR /app

EXPOSE 8000

CMD ["uvicorn", "library.main:app", "--host", "0.0.0.0", "--port", "8000"]
