"""Settings of the agent backend (environment variables)."""

import os

API_TOKEN = os.environ.get("AGENT_BACKEND_API_TOKEN", "")
# HCC-BE's inner API and files, as this service reaches them
HCC_API_URL = os.environ.get("AGENT_BACKEND_HCC_API_URL", "http://localhost:8000").rstrip("/")
INNER_API_KEY = os.environ.get("AGENT_BACKEND_INNER_API_KEY", os.environ.get("INNER_API_KEY", ""))
# the agent sandbox, as this service reaches it
SANDBOX_URL = os.environ.get("AGENT_BACKEND_SANDBOX_URL", "http://localhost:5004").rstrip("/")
SANDBOX_TOKEN = os.environ.get("AGENT_BACKEND_SANDBOX_TOKEN", "")
# what a job in the sandbox uses to reach this service's stub and HCC-BE's files
STUB_URL_FOR_SANDBOX = os.environ.get("AGENT_BACKEND_STUB_URL_FOR_SANDBOX", "http://host.docker.internal:5050/agent-stub")
FILES_URL_FOR_SANDBOX = os.environ.get("AGENT_BACKEND_FILES_URL_FOR_SANDBOX", "http://host.docker.internal:8000").rstrip("/")
STUB_SECRET = os.environ.get("AGENT_BACKEND_STUB_SECRET", API_TOKEN or "hcc-agent-stub")
REDIS_URL = os.environ.get("AGENT_BACKEND_REDIS_URL", "redis://localhost:6379/0")
HOME_ROOT = "/home/dify"
WORKSPACE_ROOT = "/workspace"
SNAPSHOT_ROOT = "/home/dify/.snapshots"
EVENTS_TTL_SECONDS = int(os.environ.get("AGENT_BACKEND_EVENTS_TTL_SECONDS", "86400"))
