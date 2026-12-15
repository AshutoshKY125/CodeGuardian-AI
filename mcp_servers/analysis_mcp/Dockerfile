# analysis-mcp: bundles the static analysers. Build from repo root:
#   docker build -f mcp_servers/analysis_mcp/Dockerfile -t analysis-mcp .
FROM python:3.11-slim
ARG GITLEAKS_VERSION=8.30.1
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates git \
 && curl -fsSL -o /tmp/gl.tgz "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz" \
 && curl -fsSL -o /tmp/sums.txt "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_checksums.txt" \
 && cd /tmp && grep " gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz$" sums.txt | sed 's/gitleaks_.*/gl.tgz/' | sha256sum -c - \
 && tar -xzf gl.tgz -C /usr/local/bin gitleaks && rm -f /tmp/gl.tgz /tmp/sums.txt \
 && apt-get purge -y curl && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt "bandit>=1.8" "pip-audit>=2.7" "semgrep>=1.100" "ruff>=0.8"
COPY common/ common/
COPY mcp_servers/ mcp_servers/
RUN useradd --create-home --uid 10001 appuser
USER appuser
ENV MCP_HOST=0.0.0.0 PORT=8000 CG_WORK_ROOT=/work
EXPOSE 8000
CMD ["python", "-m", "mcp_servers.analysis_mcp.server"]
