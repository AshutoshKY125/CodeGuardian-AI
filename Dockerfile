# Shared image for CodeGuardian Python services (Phase 9; hardened further in Phase 12).
# Build from the repo root so common/ is in the context:
#   docker build --build-arg APP=services.scanner_agent.main:app -t scanner-agent .
FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
# git is needed by repo-mcp (shallow clones of the repositories under review)
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY common/ common/
COPY services/ services/
COPY mcp_servers/ mcp_servers/
COPY rag/ rag/
RUN useradd --create-home --uid 10001 appuser && mkdir -p /work && chown appuser /work
USER appuser
ARG APP
ENV APP=${APP} PORT=8000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health')" || exit 1
# APP is either a uvicorn target ("pkg.module:app") or a python module ("-m pkg.module") for MCP servers
CMD ["sh", "-c", "case \"$APP\" in -m*) exec python $APP ;; *) exec uvicorn \"$APP\" --host 0.0.0.0 --port \"$PORT\" ;; esac"]
