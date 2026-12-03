"""Inner API routes of the enterprise and billing services, as the Community edition answers them [Hợp đồng: flow zy].

The routes exist (another method answers 405) but answer 404 not_found whether or not the inner key is given: the
services behind them run only in the enterprise and cloud editions. Errors are JSON, as on every inner API route.
"""

from django.http import JsonResponse

from core.errors import NOT_FOUND_MESSAGE


def _json(status: int, code: str, message: str) -> JsonResponse:
    return JsonResponse({"code": code, "message": message, "status": status}, status=status)


def enterprise_route(*methods: str):
    def view(request, **kwargs):
        if request.method not in methods:
            resp = _json(405, "method_not_allowed", "The method is not allowed for the requested URL.")
            resp["Allow"] = ", ".join([*methods, "OPTIONS"])
            return resp
        return _json(404, "not_found", NOT_FOUND_MESSAGE)

    return view
