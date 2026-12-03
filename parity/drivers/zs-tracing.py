"""Flow (zs): app tracing to every provider of Dify 1.20.0, each pointed at the harness's fake provider
(fake-http/tracing.py, and the parity-fakes container for the https and gRPC endpoints), in workspace B with the
model-proxy models:

  config     trace-config routes: provider missing or unknown, invalid configurations, a check the provider refuses,
             saving, reading (secrets masked), saving again (conflict), updating, activating, deleting
  export     for each provider: tracing switched on for a chat app and a workflow app, one chat message and one workflow
             run, then what the provider received (credential check and export calls, ids and times reduced)
  jobs       the trace jobs that run by name: sweeping old trace payloads, reconciling application traces, the
             community telemetry heartbeat (sent to the fake provider through TELEMETRY_ENDPOINT)

Record after `parity fakes up` and `parity sides up` (Dify trusts the harness CA through docker/workflow-sides.yaml).
"""

import time

from paritylib import jobs, toolsteps, wf
from paritylib.toolsteps import LLM_B

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
F = "http://host.docker.internal:8093/trace"
def lan_address() -> str:
    """The machine's address on its default route (not 127.0.0.1: Dify's containers reach the host there)."""
    import socket

    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))  # no packet is sent: the kernel only picks the outgoing interface
        return probe.getsockname()[0]
    finally:
        probe.close()


EXPORT_WAIT = 10  # seconds (zs rec-1: Langfuse's workflow export came after the snapshot)
THINK = 1.5
PROVIDERS = {
    "langfuse": {"public_key": "pk-lf-parity", "secret_key": "sk-lf-parity", "host": f"{F}/langfuse"},
    "langsmith": {"api_key": "lsv2-parity", "project": "parity", "endpoint": "https://langsmith.parity.internal"},
    "opik": {"api_key": "opik-parity", "project": "parity", "workspace": "parity-ws", "url": f"{F}/opik/api/"},
    "weave": {"api_key": "weave-parity", "entity": "parity", "project": "parity", "endpoint": "https://weave.parity.internal",
              "host": "https://weave.parity.internal"},
    # OTLP over gRPC: the fake collector at the Mac's LAN address, which Dify's containers and HCC-BE (on the host) both
    # reach ({lan}: the address of the machine's default route, compared as <ip>)
    "arize": {"api_key": "arize-parity", "space_id": "parity-space", "project": "parity", "endpoint": "http://{lan}:4317"},
    "phoenix": {"api_key": "phoenix-parity", "project": "parity", "endpoint": f"{F}/phoenix"},
    "aliyun": {"app_name": "parity", "license_key": "lk-parity", "endpoint": f"{F}/aliyun"},
    "mlflow": {"tracking_uri": f"{F}/mlflow", "experiment_id": "1", "username": "parity", "password": "parity-pass"},
    "databricks": {"experiment_id": "1", "host": "https://databricks.parity.internal", "personal_access_token": "dapi-parity"},
    "tencent": {"token": "tencent-parity", "endpoint": "http://{lan}:4317", "service_name": "parity"},
    "otel": {"endpoint": f"{F}/otel/v1/traces"},
}


def chat_config() -> dict:
    return {"pre_prompt": "Trả lời ngắn trong một câu.", "prompt_type": "simple", "chat_prompt_config": {}, "completion_prompt_config": {},
            "user_input_form": [], "dataset_query_variable": "", "opening_statement": "", "suggested_questions": [],
            "more_like_this": {"enabled": False}, "suggested_questions_after_answer": {"enabled": False},
            "speech_to_text": {"enabled": False}, "text_to_speech": {"enabled": False, "voice": "", "language": ""},
            "retriever_resource": {"enabled": False}, "sensitive_word_avoidance": {"enabled": False, "type": "", "config": {}},
            "agent_mode": {"enabled": False, "max_iteration": 5, "strategy": "function_call", "tools": []}, "model": LLM_B,
            "dataset_configs": {"retrieval_model": "multiple", "top_k": 4, "reranking_enable": False, "datasets": {"datasets": []}},
            "file_upload": {"image": {"enabled": False, "number_limits": 3, "detail": "high", "transfer_methods": ["remote_url", "local_file"]}},
            "external_data_tools": []}


def setup(c, ctx, apps: list) -> tuple[str, str]:
    c.step("setup")
    chat = wf.create_app(c, f"parity zs chat {ctx.nonce}", "chat")
    apps.append(chat)
    c.post(f"/console/api/apps/{chat}/model-config", json=chat_config())
    flow = wf.create_app(c, f"parity zs wf {ctx.nonce}", "workflow")
    apps.append(flow)
    g = wf.Graph()
    g.node("start", "start", "Bắt đầu", variables=[wf.var("cau_hoi")])
    wf.llm_node(g, "llm", "Trả lời ngắn.", "{{#start.cau_hoi#}}")
    g.node("end", "end", "Kết thúc", outputs=wf.end_outputs(("tra_loi", "llm", "text")))
    g.chain("start", "llm", "end")
    wf.Draft(c, flow).sync(g.build())
    toolsteps.publish(c, flow)
    return chat, flow


def config_routes(c, chat: str):
    c.step("config:errors")
    T = f"/console/api/apps/{chat}/trace-config"
    c.get(T, **E)
    c.get(T, params={"tracing_provider": "khong-co"}, **E)
    c.get(T, params={"tracing_provider": "langfuse"})
    for body in ({}, {"tracing_provider": "langfuse"}, {"tracing_provider": "khong-co", "tracing_config": {}},
                 {"tracing_provider": "langfuse", "tracing_config": {}},
                 {"tracing_provider": "langfuse", "tracing_config": {"public_key": "pk", "secret_key": "sk", "host": "khong-phai-url"}},
                 {"tracing_provider": "langfuse", "tracing_config": {"public_key": "pk", "secret_key": "sk", "host": "http://host.docker.internal:8093/status/401"}},
                 {"tracing_provider": "langsmith", "tracing_config": {"api_key": "x", "project": "p", "endpoint": "http://khong-https"}}):
        c.post(T, json=body, **E)
    c.patch(T, json={"tracing_provider": "langfuse", "tracing_config": {"public_key": "x"}}, **E)
    c.delete(T, params={"tracing_provider": "langfuse"}, **E)
    c.delete(T, **E)
    c.post(f"/console/api/apps/{chat}/trace", json={"enabled": True, "tracing_provider": "langfuse"}, **E)
    for provider in PROVIDERS:
        c.get(f"/console/api/apps/{chat}/trace-capabilities", params={"tracing_provider": provider}, **E)


def provider_round(c, ctx, provider: str, chat: str, flow: str):
    c.step(f"{provider}:config")
    jobs.traces_reset(c)
    cfg = {k: v.replace("{lan}", lan_address()) if isinstance(v, str) else v for k, v in PROVIDERS[provider].items()}
    saved = c.post(f"/console/api/apps/{chat}/trace-config", json={"tracing_provider": provider, "tracing_config": cfg}, **E)
    c.get(f"/console/api/apps/{chat}/trace-config", params={"tracing_provider": provider}, **E)
    if saved.status_code >= 300:
        c.state(f"{provider}:refused", traces=[provider, "grpc"])
        return
    c.post(f"/console/api/apps/{chat}/trace-config", json={"tracing_provider": provider, "tracing_config": cfg}, **E)
    c.patch(f"/console/api/apps/{chat}/trace-config", json={"tracing_provider": provider, "tracing_config": cfg}, **E)
    c.post(f"/console/api/apps/{flow}/trace-config", json={"tracing_provider": provider, "tracing_config": cfg, "activate": True}, **E)
    c.post(f"/console/api/apps/{chat}/trace", json={"enabled": True, "tracing_provider": provider})
    c.get(f"/console/api/apps/{chat}/trace")
    c.get(f"/console/api/apps/{flow}/trace")
    c.step(f"{provider}:run")
    time.sleep(THINK)
    answer = c.post(f"/console/api/apps/{chat}/chat-messages", json={"response_mode": "blocking", "conversation_id": "", "query": "Xin chào",
                                                                      "inputs": {}, "model_config": chat_config(), "files": []}, **E)
    time.sleep(THINK)
    run = wf.Draft(c, flow).run({"cau_hoi": "Hạng B là gì?"}, expect=None)
    time.sleep(EXPORT_WAIT)  # traces leave through the worker's trace queue: every export has arrived after this
    c.state(f"{provider}:exported", traces=[provider, "grpc"], rows=[
        {"table": "trace_app_config", "column": "app_id", "ids": [chat, flow], "columns": ["tracing_provider", "is_active"]}])
    message = (answer.json() or {}).get("message_id") if answer.status_code == 200 else None
    if message:
        c.get(f"/console/api/apps/{chat}/trace-runs/message/{message}", **E)
    run_id = wf.run_id(run) if run.status_code == 200 else None
    if run_id:
        c.get(f"/console/api/apps/{flow}/trace-runs/workflow/{run_id}", **E)
    c.step(f"{provider}:off")
    c.post(f"/console/api/apps/{chat}/trace", json={"enabled": False, "tracing_provider": provider})
    c.post(f"/console/api/apps/{flow}/trace", json={"enabled": False, "tracing_provider": provider}, **E)
    c.delete(f"/console/api/apps/{chat}/trace-config", params={"tracing_provider": provider}, **E)
    c.delete(f"/console/api/apps/{flow}/trace-config", params={"tracing_provider": provider}, **E)
    c.delete(f"/console/api/apps/{chat}/trace-config", params={"tracing_provider": provider}, **E)
    c.get(f"/console/api/apps/{chat}/trace")


def trace_jobs(c):
    c.step("jobs")
    jobs.traces_reset(c)
    jobs.job(c, "tasks.trace_delivery_task.sweep_trace_payloads")
    jobs.job(c, "tasks.application_trace_task.reconcile_application_traces", env={"ENABLE_APPLICATION_TRACE_RECONCILE_TASK": "true"})
    jobs.job(c, "community_telemetry.send_heartbeat", env={"TELEMETRY_ENDPOINT": f"{F}/telemetry", "TELEMETRY_FALLBACK_ENDPOINT": f"{F}/telemetry-fallback"})
    jobs.job(c, "community_telemetry.send_heartbeat", env={"TELEMETRY_ENDPOINT": f"{F}/telemetry", "DISABLE_TELEMETRY": "true"})
    jobs.job(c, "community_telemetry.send_heartbeat", env={"TELEMETRY_ENDPOINT": f"{F}/telemetry", "DO_NOT_TRACK": "1"})
    jobs.job(c, "community_telemetry.send_heartbeat", env={"TELEMETRY_ENDPOINT": f"{F}/telemetry", "CI": "true"})
    c.state("jobs:telemetry", traces=["telemetry", "telemetry-fallback"])


def run(c, ctx):
    toolsteps.prepare_b(c, ctx)
    apps: list[str] = []
    try:
        chat, flow = setup(c, ctx, apps)
        config_routes(c, chat)
        for provider in PROVIDERS:
            provider_round(c, ctx, provider, chat, flow)
        trace_jobs(c)
    finally:
        c.step("cleanup")
        for app in apps:
            c.delete(f"/console/api/apps/{app}", expect=(204, 404))
        toolsteps.cleanup_b(c)
