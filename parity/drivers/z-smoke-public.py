"""Smoke flow: public console routes only, no credentials. Checks the recorder/replay pipeline itself."""


def run(c, ctx):
    c.step("public")
    c.get("/console/api/ping")
    c.get("/console/api/system-features")
    c.get("/console/api/setup")
    c.get("/console/api/init")

    c.step("error-contract")  # error body shape and status of a failed sign-in
    c.post("/console/api/login", json={"email": f"nobody-{ctx.nonce}@example.com", "password": "bm9wZQ==", "remember_me": False},
           expect=(400, 401, 403))
    c.get("/console/api/account/profile", expect=(401,))
