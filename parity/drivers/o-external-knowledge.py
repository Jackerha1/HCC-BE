"""Flow (o): external knowledge API: register the harness's external knowledge server
(external-kb/server.py, `bin/parity up external-kb`), build an external dataset on it and test
retrieval. See flows/o-external-knowledge.md."""

ENDPOINT = "http://host.docker.internal:8092"  # the harness server as Dify's containers reach the host
KEY = "parity-external-kb-key"
RETRIEVAL = {"top_k": 3, "score_threshold": 0.0, "score_threshold_enabled": False}


def run(c, ctx):
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    E = {"expect": None}
    A = "/console/api/datasets/external-knowledge-api"
    api_id = dataset_id = None
    try:
        c.step("api")
        c.get(A, params={"page": 1, "limit": 10})
        c.post(A, json={"name": f"parity o bad {ctx.nonce}", "settings": {"endpoint": ENDPOINT, "api_key": "wrong-key"}}, **E)
        c.post(
            A,
            json={"name": f"parity o none {ctx.nonce}", "settings": {"endpoint": "http://host.docker.internal:8099", "api_key": KEY}},
            **E,
        )
        c.post(A, json={"name": "", "settings": {"endpoint": ENDPOINT, "api_key": KEY}}, **E)
        api = c.post(
            A,
            json={
                "name": f"parity o {ctx.nonce}",
                "description": "Máy chủ tri thức ngoài của bộ đối chiếu",
                "settings": {"endpoint": ENDPOINT, "api_key": KEY},
            },
        ).json()
        api_id = api["id"]
        c.get(A, params={"page": 1, "limit": 10, "keyword": ctx.nonce})
        c.get(f"{A}/{api_id}")
        c.patch(f"{A}/{api_id}", json={"name": f"parity o {ctx.nonce} (sửa)", "settings": {"endpoint": ENDPOINT, "api_key": KEY}})
        c.get(f"{A}/{api_id}/use-check")

        c.step("dataset")
        c.post(
            "/console/api/datasets/external",
            json={"external_knowledge_api_id": api_id, "external_knowledge_id": "gplx-tt12", "name": ""},
            **E,
        )
        dataset = c.post(
            "/console/api/datasets/external",
            json={
                "external_knowledge_api_id": api_id,
                "external_knowledge_id": "gplx-tt12",
                "name": f"parity o {ctx.nonce}",
                "description": "Kho ngoài",
                "external_retrieval_model": RETRIEVAL,
            },
        ).json()
        dataset_id = dataset["id"]
        B = f"/console/api/datasets/{dataset_id}"
        c.get(B)
        c.get(f"{A}/{api_id}/use-check")
        c.get("/console/api/datasets", params={"page": 1, "limit": 30, "keyword": ctx.nonce})
        c.state("external-dataset", datasets=[dataset_id])

        c.step("hit-testing")
        c.post(f"{B}/external-hit-testing", json={"query": "đổi giấy phép lái xe", "external_retrieval_model": RETRIEVAL})
        c.post(
            f"{B}/external-hit-testing",
            json={
                "query": "giấy phép lái xe quốc tế",
                "external_retrieval_model": {"top_k": 1, "score_threshold": 0.5, "score_threshold_enabled": True},
            },
        )
        c.post(f"{B}/hit-testing", json={"query": "đổi giấy phép lái xe"}, **E)
        c.patch(
            B,
            json={
                "external_retrieval_model": {"top_k": 2, "score_threshold": 0.2, "score_threshold_enabled": True},
                "external_knowledge_id": "gplx-luat36",
                "external_knowledge_api_id": api_id,
            },
        )
        c.get(B)
        c.post(f"{B}/external-hit-testing", json={"query": "Hạng B1"})
        c.get(f"{B}/queries", params={"page": 1, "limit": 10})
        c.state("after-hit-testing", datasets=[dataset_id])

        c.step("delete-api-in-use")
        c.delete(f"{A}/{api_id}", **E)  # Dify 1.20.0 deletes it although a dataset still uses it
        c.get(B)
        c.post(f"{B}/external-hit-testing", json={"query": "Hạng B1"}, **E)
    finally:
        c.step("cleanup")
        if dataset_id:
            c.delete(f"/console/api/datasets/{dataset_id}")
        if api_id:
            c.delete(f"{A}/{api_id}", **E)
    c.get(f"{A}/{api_id}", **E)
    c.state("deleted", datasets=[dataset_id] if dataset_id else [])
