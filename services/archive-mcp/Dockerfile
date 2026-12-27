# syntax=docker/dockerfile:1.7
# vps1777 archive-mcp — python:3.12-slim non-root.
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS builder
COPY --from=ghcr.io/astral-sh/uv:0.5.18@sha256:e2101b9e627153b8fe4e8a1249cc4194f1b38ece7f28a5a9b8f958e3b560e69c /uv /uvx /usr/local/bin/
# UV_PROJECT_ENVIRONMENT=/opt/venv: venv nel path finale → shebang corretti nel runtime.
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /build
# 🔒 IL LOCK ENTRA NELLA BUILD (rilievo `23cc4783`, round-16). Prima qui c'era
#   solo `pyproject.toml` e `uv sync` senza `--frozen`: **ogni ricostruzione
#   risolveva le dipendenze da capo** e poteva prendere una minore nuova.
#   ⚠️ E i lock che c'erano NON servivano a niente: `nb1777-mcp` e `nb1777-bot`
#   avevano `uv.lock` nel repo e **nessun Dockerfile lo copiava** — versionato e
#   mai usato. *Il file esisteva, la garanzia no.*
# 🔑 `--frozen` è la metà che conta: senza, `uv sync` **riscriverebbe** il lock
#   se non combacia col pyproject, e la build tornerebbe a decidere da sé. Con
#   `--frozen` fallisce e lo dice — che è ciò che deve fare un lock.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project
COPY app ./app
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev

FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
# `apt-get upgrade` (21/11/2026): la base è fissata per digest, e fra la sua costruzione e la
# nostra Debian pubblica correzioni (zlib1g, nella scansione del 21/11). Senza upgrade restavano
# fuori fino al digest successivo. La release costruisce senza cache: l'upgrade è sempre fresco.
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends tini ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd -g 1000 app && useradd -u 1000 -g 1000 -m -s /sbin/nologin app

# Il pip della BASE è peso morto qui: le dipendenze le installa uv nel builder
# (/opt/venv) e a runtime nessuno lo chiama — ma è l'unica fonte di CVE
# ricorrenti sulle immagini (issue #263: 6 CVE con fix che python:3.12-slim
# non porta ancora). Un tool inutilizzato che accumula CVE si rimuove.
RUN python -m pip uninstall -y pip
RUN mkdir -p /var/lib/archive/db /var/lib/archive/data && chown -R app:app /var/lib/archive
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /build/app /app/app
# Il costruttore dell'indice semantico (26/09/2026): il job notturno sulla VPS
# (`vps1777 indice-notturno`, servizio compose `indice-notturno`) gira in QUESTA
# immagine perché è l'ambiente in cui il server legge l'indice — stesse versioni
# di onnxruntime, tokenizers e sqlite-vec. Un file, stdlib più `app.semantica`.
COPY tools/costruisci_indice.py tools/costruisci_temi.py /app/tools/
# Versione iniettata dalla CI di release (build-arg); nei build locali resta dev.
ARG VPS1777_VERSION=0.0.0-dev
ENV PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    ORT_DISABLE_TELEMETRY=1 \
    VPS1777_VERSION=${VPS1777_VERSION}
WORKDIR /app
USER app
EXPOSE 8002
ENTRYPOINT ["tini", "--", "python", "-m", "app"]
