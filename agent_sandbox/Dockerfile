# The agent sandbox: shell jobs of agent runs, one home and workspace per binding.
FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends bash coreutils findutils grep sed gawk curl unzip zip ca-certificates zstd \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir "starlette>=0.47" "uvicorn>=0.30" \
    && useradd --create-home --home-dir /home/dify --uid 1000 dify \
    && mkdir -p /workspace && chown dify:dify /workspace
COPY server.py /opt/sandbox/server.py
COPY dify_agent_cli.py /usr/local/bin/dify-agent
RUN chmod 755 /usr/local/bin/dify-agent
USER dify
WORKDIR /workspace
ENV SANDBOX_HOME=/home/dify PYTHONUNBUFFERED=1
EXPOSE 5004
CMD ["python", "-m", "uvicorn", "--app-dir", "/opt/sandbox", "server:app", "--host", "0.0.0.0", "--port", "5004"]
