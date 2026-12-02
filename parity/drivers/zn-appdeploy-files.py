"""Flow (zn): the app-deploy file routes (`/files/appdeploy/*`). Each needs a file grant that nothing in Dify 1.20.0
Community hands out: without one, or with a malformed one in a header or the query, every route answers 401
grant_invalid. No workspace data is used."""

from paritylib import jobs, toolsteps

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
AD = "/files/appdeploy"
ROUTES = [("GET", f"{AD}/00000000-0000-0000-0000-000000000000/content"), ("POST", f"{AD}/produced"), ("POST", f"{AD}/remote-upload"),
          ("POST", f"{AD}/resolve"), ("POST", f"{AD}/upload")]
GRANTS = [{}, {"Authorization": "Bearer khong-hop-le"}, {"X-File-Grant": "khong-hop-le"}]


def run(c, ctx):
    c.step("no-grant")
    for method, path in ROUTES:
        for headers in GRANTS:
            c.request(method, path, json={} if method == "POST" else None, headers=headers, csrf=False, **E)
    c.step("query-grant")
    c.get(f"{AD}/00000000-0000-0000-0000-000000000000/content", params={"grant": "khong-hop-le"}, csrf=False, **E)
    c.post(f"{AD}/upload", files={"file": ("a.txt", b"x", "text/plain")}, csrf=False, **E)
