"""Background jobs of the CLI API [Hợp đồng: task name and arguments of Dify 1.20.0, flow zy]."""

from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db.models import Q

from core.timefmt import utcnow


@shared_task(name="schedule.clean_oauth_access_tokens_task.clean_oauth_access_tokens_task")
def clean_oauth_access_tokens_task():
    """Removes the CLI's bearer tokens that expired or were revoked more than OAUTH_ACCESS_TOKEN_RETENTION_DAYS ago."""
    from .models import OAuthAccessToken

    if not settings.ENABLE_CLEAN_OAUTH_ACCESS_TOKENS_TASK:
        return 0
    cutoff = utcnow() - timedelta(days=settings.OAUTH_ACCESS_TOKEN_RETENTION_DAYS)
    deleted, _ = OAuthAccessToken.objects.filter(Q(expires_at__lt=cutoff) | Q(revoked_at__lt=cutoff)).delete()
    return deleted
