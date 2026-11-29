"""Flow (g): the api process's own root routes (/health, /threads, /db-pool-stat).

Dify's nginx does not route these paths, so this flow is recorded through a temporary proxy straight
to the api container (see flows/g-root-endpoints.md). Without ADMIN_API_KEY_ENABLE the two
diagnostic routes refuse every caller.
"""


def run(c, ctx):
    c.step("health")
    c.get("/health")
    c.post("/health", expect=(405,))
    c.step("admin-key-routes")
    c.get("/threads", expect=(401,))
    c.get("/threads", headers={"Authorization": "Bearer parity-wrong-admin-key"}, expect=(401,))
    c.get("/db-pool-stat", expect=(401,))
    c.get("/db-pool-stat", headers={"Authorization": "Bearer parity-wrong-admin-key"}, expect=(401,))
