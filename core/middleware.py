"""Turns API errors into responses and adds the headers every Dify response carries."""

import logging

from django.conf import settings

from .errors import API_ERRORS, internal_error

logger = logging.getLogger(__name__)


class ApiResponseMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response["X-Version"] = settings.APP_VERSION
        response["X-Env"] = settings.DEPLOY_ENV
        return response

    def process_exception(self, request, exception):
        if isinstance(exception, API_ERRORS):
            return exception.response()
        logger.exception("unhandled error on %s %s", request.method, request.path)
        return internal_error().response()
