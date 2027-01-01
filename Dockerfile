# ---------------------------------------------------------------------------
# Stage 1: build the Next.js frontend as a self-contained "standalone" server.
# Only the traced runtime files end up in the final image (no npm, no full node_modules).
# ---------------------------------------------------------------------------
FROM node:26-bookworm-slim AS frontend-builder

ENV NEXT_TELEMETRY_DISABLED=1 \
    NEXT_STANDALONE=1

WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---------------------------------------------------------------------------
# Stage 2: runtime image (Python API + FinBERT + Node binary for the frontend)
# ---------------------------------------------------------------------------
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore \
    HF_HOME=/opt/huggingface \
    NEXT_TELEMETRY_DISABLED=1 \
    APP_ENV=production \
    PORT=7860 \
    DEBIAN_FRONTEND=noninteractive

# curl: health checks in start.sh / HEALTHCHECK. libstdc++6: required by the Node binary.
# No compiler toolchain needed: every Python dependency ships manylinux wheels.
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    ca-certificates \
    libstdc++6 \
    && rm -rf /var/lib/apt/lists/*

# Node.js runtime only (same Debian release as the builder stage, so glibc matches)
COPY --from=frontend-builder /usr/local/bin/node /usr/local/bin/node

# Everything the app runs is installed by root and belongs to root. The user it runs as, with the ID that Hugging Face
# Spaces expects, can only write to /app/data, so whoever broke into it could not leave anything behind in the code.
RUN useradd -m -u 1000 user

WORKDIR /app

# Runtime dependencies at the versions the test suite ran on, each file checked against its hash. The second index
# is where PyTorch publishes its CPU build, which keeps the image free of GPU libraries. pip is not needed any more.
COPY requirements.docker.lock ./
# nosemgrep: dockerfile-pip-extra-index-url - only files with these hashes get in, whichever index they come from
RUN pip install --no-deps --require-hashes --requirement requirements.docker.lock \
    --extra-index-url https://download.pytorch.org/whl/cpu \
    && python -m pip uninstall -y -q pip

# FinBERT comes in the image, at the revision that src/nlp/finbert_engine.py loads, and nothing is downloaded later
ARG FINBERT_REVISION=0bc2ac10dda6929bcb1f77ccc43c7ec5c424f031
RUN python -c "import sys; from transformers import AutoTokenizer, AutoModelForSequenceClassification; AutoTokenizer.from_pretrained('ProsusAI/finbert', revision=sys.argv[1]); AutoModelForSequenceClassification.from_pretrained('ProsusAI/finbert', revision=sys.argv[1], use_safetensors=True)" "$FINBERT_REVISION"
ENV HF_HUB_OFFLINE=1

# System security updates. The CI passes the date, or its cache would keep serving the updates of an old build
ARG PACKAGES_DATE
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*

# Standalone frontend server + static assets
COPY --from=frontend-builder /build/.next/standalone ./frontend/
COPY --from=frontend-builder /build/.next/static ./frontend/.next/static

COPY src/ ./src/
# Tests and CI workflow are read (not run) by /api/project/quality to report test and CI facts
COPY tests/ ./tests/
COPY .github/workflows/ci.yml ./.github/workflows/ci.yml
COPY start.sh ./
RUN chmod +x start.sh && install -d -o user -g user data data/bronze

USER user
ENV HOME=/home/user

EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD curl -fs http://127.0.0.1:8080/api/health && curl -fs -o /dev/null http://127.0.0.1:7860/ || exit 1

CMD ["./start.sh"]
