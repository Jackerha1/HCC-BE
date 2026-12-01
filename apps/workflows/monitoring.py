"""Logs and statistics of a workflow app's published runs [Hợp đồng: workflow app log fields id,
workflow_run, details, evaluation, created_from, created_by_role, created_by_account,
created_by_end_user, created_at; statistics rows {date, runs | terminal_count | token_count |
interactions}].

Measured on Dify 1.20.0 (flow s):
- app logs list newest first, paged (page, limit, total, has_more); "detail=true" adds
  details {"trigger_metadata": {}}; filters status, created_by_end_user_session_id and keyword
- keyword matches the run's stored inputs and outputs as Dify keeps them (JSON with non-ASCII text
  escaped), so a keyword with Vietnamese letters finds nothing
- statistics count the runs of the published app (triggered_from "app-run"), grouped by day in the
  account's time zone; start/end ("YYYY-MM-DD HH:MM") are read in that time zone; days without runs
  are left out
"""

import json
from collections import defaultdict
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from core.errors import ApiError
from core.payload import query
from core.timefmt import epoch

from .fields import _creator
from .models import WorkflowAppLog, WorkflowRun


class AppLogQuery(BaseModel):
    keyword: str | None = None
    status: str | None = None
    created_at__before: str | None = None
    created_at__after: str | None = None
    created_by_end_user_session_id: str | None = None
    created_by_account: str | None = None
    detail: bool = False
    page: int = 1
    limit: int = 20


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ApiError(400, "invalid_param", f"Invalid datetime: {value}") from exc
    return parsed.astimezone(UTC).replace(tzinfo=None) if parsed.tzinfo else parsed


def _ascii_json(text: str | None) -> str:
    try:
        return json.dumps(json.loads(text), sort_keys=False).lower() if text else ""
    except ValueError:
        return (text or "").lower()


def _run_brief(run: WorkflowRun) -> dict:
    return {"id": str(run.id), "version": run.version, "status": run.status, "triggered_from": run.triggered_from, "error": run.error,
            "elapsed_time": run.elapsed_time, "total_tokens": run.total_tokens, "total_steps": run.total_steps,
            "created_at": epoch(run.created_at), "finished_at": epoch(run.finished_at), "exceptions_count": run.exceptions_count}


def app_logs(request, app, service: bool = False) -> dict:
    """The app log list; the Service API's rows have no "evaluation" key (flow u)."""
    from apps.accounts.models import Account
    from apps.applications.models import EndUser

    q = query(request, AppLogQuery)
    logs = WorkflowAppLog.objects.filter(tenant_id=app.tenant_id, app_id=app.id)
    before, after = _parse_time(q.created_at__before), _parse_time(q.created_at__after)
    if before:
        logs = logs.filter(created_at__lte=before)
    if after:
        logs = logs.filter(created_at__gte=after)
    if q.status:
        logs = logs.filter(workflow_run_id__in=WorkflowRun.objects.filter(app_id=app.id, status=q.status).values("id"))
    if q.created_by_end_user_session_id:
        users = EndUser.objects.filter(tenant_id=app.tenant_id, session_id=q.created_by_end_user_session_id).values("id")
        logs = logs.filter(created_by_role="end_user", created_by__in=users)
    if q.created_by_account:
        logs = logs.filter(created_by_role="account", created_by__in=Account.objects.filter(email=q.created_by_account).values("id"))
    logs = logs.order_by("-created_at", "-id")
    keyword = (q.keyword or "").lower()
    start = (q.page - 1) * q.limit
    if keyword:  # matched on the stored JSON as Dify keeps it (see the module notes), so in Python
        matched = []
        runs = {r.id: r for r in WorkflowRun.objects.filter(id__in=logs.values("workflow_run_id"))}
        for log in logs:
            run = runs.get(log.workflow_run_id)
            if run is not None and (keyword in _ascii_json(run.inputs) or keyword in _ascii_json(run.outputs)):
                matched.append(log)
        total, page = len(matched), matched[start:start + q.limit]
    else:
        total, page = logs.count(), list(logs[start:start + q.limit])
    runs = {r.id: r for r in WorkflowRun.objects.filter(id__in=[log.workflow_run_id for log in page])}
    data = []
    for log in page:
        run = runs.get(log.workflow_run_id)
        if run is None:
            continue
        account, user = _creator(log.created_by_role, log.created_by)
        row = {"id": str(log.id), "workflow_run": _run_brief(run), "details": {"trigger_metadata": {}} if q.detail else None,
               "evaluation": [], "created_from": log.created_from, "created_by_role": log.created_by_role,
               "created_by_account": account, "created_by_end_user": user, "created_at": epoch(log.created_at)}
        if service:
            row.pop("evaluation")
        data.append(row)
    return {"page": q.page, "limit": q.limit, "total": total, "has_more": total > start + q.limit, "data": data}


class StatisticsQuery(BaseModel):
    start: str | None = None
    end: str | None = None


def _zone(account) -> ZoneInfo:
    try:
        return ZoneInfo(account.timezone or "UTC")
    except (KeyError, ValueError):
        return ZoneInfo("UTC")


def _local_bound(value: str | None, zone: ZoneInfo) -> datetime | None:
    if not value:
        return None
    try:
        local = datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=zone)
    except ValueError as exc:
        raise ApiError(400, "invalid_param", f"Invalid datetime format: {value}") from exc
    return local.astimezone(UTC).replace(tzinfo=None)


def statistics(request, app, account, kind: str) -> dict:
    q = query(request, StatisticsQuery)
    zone = _zone(account)
    rows = WorkflowRun.objects.filter(tenant_id=app.tenant_id, app_id=app.id, triggered_from="app-run")
    start, end = _local_bound(q.start, zone), _local_bound(q.end, zone)
    if start:
        rows = rows.filter(created_at__gte=start)
    if end:
        rows = rows.filter(created_at__lt=end)
    days: dict[str, list[WorkflowRun]] = defaultdict(list)
    for run in rows.order_by("created_at"):
        day = run.created_at.replace(tzinfo=UTC).astimezone(zone).strftime("%Y-%m-%d")
        days[day].append(run)
    data = []
    for day in sorted(days):
        runs = days[day]
        users = {(r.created_by_role, str(r.created_by)) for r in runs}
        if kind == "daily-conversations":
            data.append({"date": day, "runs": len(runs)})
        elif kind == "daily-terminals":
            data.append({"date": day, "terminal_count": len(users)})
        elif kind == "token-costs":
            data.append({"date": day, "token_count": sum(r.total_tokens or 0 for r in runs)})
        else:
            data.append({"date": day, "interactions": round(len(runs) / len(users), 2) if users else 0.0})
    return {"data": data}
