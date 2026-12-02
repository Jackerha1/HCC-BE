"""App-deploy file routes (`/files/appdeploy/*`) [Hợp đồng: answers of Dify 1.20.0, flow zn].

Every route needs a file grant. This edition, like Dify 1.20.0 Community, has nothing that hands grants out, so no
request carries a valid one: each answers 401 grant_invalid, whatever header or query parameter tries to bring one.
"""

from core.errors import ApiError


def _refused():
    return ApiError(401, "grant_invalid", "The file grant is missing, malformed, or expired.").response()


def content(request, file_id):
    return _refused()


def produced(request):
    return _refused()


def remote_upload(request):
    return _refused()


def resolve(request):
    return _refused()


def upload(request):
    return _refused()
