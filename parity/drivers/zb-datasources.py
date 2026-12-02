"""Flow (zb): data sources in workspace B. Dify's own website crawl with an API-key binding
(Firecrawl, through the fake Firecrawl API), a classic knowledge base filled from a crawl and synced
again (job sync_website_document_indexing_task); datasource plugins (Firecrawl, GitLab, Azure Blob,
Notion) installed from signed packages, their credentials, OAuth clients and authorization URLs;
pipelines whose datasource node is a website crawl, an online document or an online drive, run in
the draft and published to write documents. Notion's own API is never called: the routes that read
Notion pages are only driven where they answer without it. See flows/zb-datasources.md."""

import time

from paritylib import jobs, toolsteps, wf
from paritylib import pipeline as pl
from paritylib.pipeline import D, R
from paritylib.wf import Graph

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
APART = 1.1
FAKE = "http://host.docker.internal:5018"  # recorder side port 5018 -> fake-http (datasources.py)
FIRECRAWL_PACKAGE = "langgenius-firecrawl_datasource_0.2.15.signed.difypkg"
GITLAB_PACKAGE = "langgenius-gitlab_datasource_0.3.15.signed.difypkg"
AZURE_PACKAGE = "langgenius-azure_blob_datasource_0.2.16.signed.difypkg"
NOTION_PACKAGE = "langgenius-notion_datasource_0.1.24.signed.difypkg"
FIRECRAWL = "langgenius/firecrawl_datasource/firecrawl"
GITLAB = "langgenius/gitlab_datasource/gitlab"
AZURE = "langgenius/azure_blob_datasource/azure_blob"
NOTION = "langgenius/notion_datasource/notion_datasource"
AUTH = "/console/api/auth/plugin/datasource"
CRAWL_URL = "https://dichvucong.example.vn/thu-tuc"
AZURE_CONNECTION = (f"DefaultEndpointsProtocol=http;AccountName=parityacct;AccountKey={'cGFyaXR5' * 11}cA==;"
                    f"BlobEndpoint={FAKE}/azure/parityacct;")


def classic_website(c, ctx, datasets: list):
    """Dify's own website crawl: API-key binding, crawl, a knowledge base built from the pages."""
    c.step("apikey:list")
    c.get("/console/api/api-key-auth/data-source")
    c.step("apikey:bind")
    c.post("/console/api/api-key-auth/data-source/binding",
           json={"category": "website", "provider": "firecrawl",
                 "credentials": {"auth_type": "bearer", "config": {"api_key": "fc-bad", "base_url": f"{FAKE}/firecrawl"}}}, **E)
    c.post("/console/api/api-key-auth/data-source/binding",
           json={"category": "website", "provider": "firecrawl",
                 "credentials": {"auth_type": "bearer", "config": {"api_key": "fc-parity", "base_url": f"{FAKE}/firecrawl"}}}, **E)
    c.post("/console/api/api-key-auth/data-source/binding", json={"category": "website", "provider": "unknown",
                                                                  "credentials": {"auth_type": "bearer", "config": {"api_key": "x"}}}, **E)
    c.post("/console/api/api-key-auth/data-source/binding", json={"provider": "firecrawl"}, **E)
    sources = c.get("/console/api/api-key-auth/data-source").json().get("sources") or []
    c.step("crawl")
    job = c.post("/console/api/website/crawl", json={"provider": "firecrawl", "url": CRAWL_URL,
                                                     "options": {"crawl_sub_pages": True, "only_main_content": True, "includes": "",
                                                                 "excludes": "", "limit": 2, "max_depth": 1, "use_sitemap": False}}, **E)
    c.post("/console/api/website/crawl", json={"provider": "jinareader", "url": CRAWL_URL, "options": {"crawl_sub_pages": False}}, **E)
    c.post("/console/api/website/crawl", json={"provider": "firecrawl", "url": ""}, **E)
    job_id = (job.json() if job.status_code == 200 else {}).get("job_id")
    pages = []
    if job_id:
        c.step("crawl:status")
        done = c.poll(f"/console/api/website/crawl/status/{job_id}", lambda d: d.get("status") in ("completed", "error", "failed"),
                      params={"provider": "firecrawl"}, interval=2, expect=None)
        pages = [p.get("source_url") for p in (done.json().get("data") or [])]
    c.get("/console/api/website/crawl/status/not-a-job", params={"provider": "firecrawl"}, **E)
    c.get(f"/console/api/website/crawl/status/{job_id or 'x'}", **E)
    if pages:
        c.step("crawl:dataset")
        ds = c.post(f"{D}", json={"name": f"parity zb web {ctx.nonce}"}).json()
        datasets.append(ds["id"])
        resp = c.post(f"{D}/{ds['id']}/documents", json={
            "data_source": {"type": "website_crawl", "info_list": {"data_source_type": "website_crawl", "website_info_list": {
                "provider": "firecrawl", "job_id": job_id, "urls": pages, "only_main_content": True}}},
            "indexing_technique": "high_quality", "process_rule": {"mode": "automatic"}, "doc_form": "text_model",
            "doc_language": "Vietnamese", **pl.EMBEDDING,
            "retrieval_model": {"search_method": "semantic_search", "reranking_enable": False, "top_k": 3, "score_threshold_enabled": False,
                                "score_threshold": 0}}, **E)
        batch = (resp.json() if resp.status_code == 200 else {}).get("batch")
        if batch:
            c.poll(f"{D}/{ds['id']}/batch/{batch}/indexing-status",
                   lambda d: all(x["indexing_status"] in ("completed", "error") for x in d["data"]), interval=3)
        docs = c.get(f"{D}/{ds['id']}/documents", params={"page": 1, "limit": 20}).json()["data"]
        c.state("website-dataset", datasets=[ds["id"]])
        if docs:
            c.step("crawl:sync")
            c.get(f"{D}/{ds['id']}/documents/{docs[0]['id']}/website-sync", **E)
            c.poll(f"{D}/{ds['id']}/documents", lambda d: all(x.get("indexing_status") in ("completed", "error") for x in d["data"]),
                   params={"page": 1, "limit": 20}, interval=3)
            c.step("crawl:sync-job")
            jobs.job(c, "tasks.sync_website_document_indexing_task.sync_website_document_indexing_task", args=[ds["id"], docs[-1]["id"]])
            c.state("website-synced", datasets=[ds["id"]])
    c.step("apikey:delete")
    for source in sources:
        c.delete(f"/console/api/api-key-auth/data-source/{source['id']}", **E)
    c.delete("/console/api/api-key-auth/data-source/00000000-0000-0000-0000-000000000000", **E)
    c.get("/console/api/api-key-auth/data-source")


def notion_classic(c, ctx, datasets: list):
    """Notion through Dify's own integration: only what answers without calling api.notion.com."""
    c.step("notion:integrates")
    c.get("/console/api/data-source/integrates")
    c.patch("/console/api/data-source/integrates/00000000-0000-0000-0000-000000000000/disable", **E)
    c.patch("/console/api/data-source/integrates/00000000-0000-0000-0000-000000000000/unknown", **E)
    c.step("notion:oauth")
    c.get("/console/api/oauth/data-source/notion", **E)
    c.get("/console/api/oauth/data-source/unknown", **E)
    c.get("/console/api/oauth/data-source/callback/notion", params={"error": "access_denied"}, **E)
    c.get("/console/api/oauth/data-source/callback/notion", **E)
    c.get("/console/api/oauth/data-source/binding/notion", **E)
    c.get("/console/api/oauth/data-source/notion/00000000-0000-0000-0000-000000000000/sync", **E)
    c.step("notion:pages")
    c.get("/console/api/notion/pre-import/pages", **E)
    c.get("/console/api/notion/pre-import/pages", params={"credential_id": "00000000-0000-0000-0000-000000000000"}, **E)
    c.get("/console/api/notion/pages/00000000-0000-0000-0000-000000000000/page/preview",
          params={"credential_id": "00000000-0000-0000-0000-000000000000"}, **E)
    c.get("/console/api/notion/pages/00000000-0000-0000-0000-000000000000/page/preview", **E)
    c.post(f"{D}/notion-indexing-estimate", json={"notion_info_list": [], "process_rule": {"mode": "automatic"}, "doc_form": "text_model",
                                                  "doc_language": "Vietnamese"}, **E)
    c.post(f"{D}/notion-indexing-estimate", json={}, **E)
    c.step("notion:sync")
    if datasets:
        c.get(f"{D}/{datasets[0]}/notion/sync", **E)
        docs = c.get(f"{D}/{datasets[0]}/documents", params={"page": 1, "limit": 5}).json().get("data") or []
        if docs:
            c.get(f"{D}/{datasets[0]}/documents/{docs[0]['id']}/notion/sync", **E)
    c.get(f"{D}/00000000-0000-0000-0000-000000000000/notion/sync", **E)


def plugin_credentials(c, ctx) -> dict:
    """Datasource plugin credentials: list, add (validated against the fake services), rename, update,
    default, delete; OAuth clients and authorization URLs."""
    creds: dict = {}
    c.step("auth:list")
    c.get(f"{AUTH}/list")
    c.get(f"{AUTH}/default-list")
    c.step("auth:firecrawl")
    c.post(f"{AUTH}/{FIRECRAWL}", json={"credentials": {"firecrawl_api_key": "fc-bad", "base_url": f"{FAKE}/firecrawl"}, "name": "sai"}, **E)
    c.post(f"{AUTH}/{FIRECRAWL}", json={"credentials": {"firecrawl_api_key": "fc-parity", "base_url": f"{FAKE}/firecrawl"},
                                        "name": "Firecrawl giả"}, **E)
    # Dify lists a provider's credentials in no fixed order: each credential is first seen alone in a list
    # (so its id is numbered the same way on every run), lists of two are compared as sets.
    first = _credential_ids(c.get(f"{AUTH}/{FIRECRAWL}"))
    first = first[0] if first else None
    if first:
        creds["firecrawl"] = first
        c.post(f"{AUTH}/{FIRECRAWL}/update-name", json={"credential_id": first, "name": "Firecrawl đổi tên"}, **E)
        c.post(f"{AUTH}/{FIRECRAWL}/update-name", json={"credential_id": first, "name": ""}, **E)
        c.post(f"{AUTH}/{FIRECRAWL}/update", json={"credential_id": first, "name": "Firecrawl sửa",
                                                   "credentials": {"firecrawl_api_key": "[__HIDDEN__]", "base_url": f"{FAKE}/firecrawl"}},
               **E)
        c.post(f"{AUTH}/{FIRECRAWL}/update", json={"credential_id": first, "credentials": {"firecrawl_api_key": "fc-bad",
                                                                                         "base_url": f"{FAKE}/firecrawl"}}, **E)
    time.sleep(APART)
    c.post(f"{AUTH}/{FIRECRAWL}", json={"credentials": {"firecrawl_api_key": "fc-parity-2", "base_url": f"{FAKE}/firecrawl"}}, **E)
    second = [i for i in _credential_ids(c.get(f"{AUTH}/{FIRECRAWL}")) if i != first]
    if second:
        c.post(f"{AUTH}/{FIRECRAWL}/default", json={"id": second[0]}, **E)
        c.post(f"{AUTH}/{FIRECRAWL}/delete", json={"credential_id": second[0]}, **E)
    c.get(f"{AUTH}/{FIRECRAWL}")
    c.post(f"{AUTH}/{FIRECRAWL}/delete", json={"credential_id": "00000000-0000-0000-0000-000000000000"}, **E)
    c.post(f"{AUTH}/{FIRECRAWL}/default", json={"id": "00000000-0000-0000-0000-000000000000"}, **E)
    c.step("auth:gitlab")
    c.post(f"{AUTH}/{GITLAB}", json={"credentials": {"access_token": "glpat-bad", "gitlab_url": f"{FAKE}/gitlab"}, "name": "sai"}, **E)
    c.post(f"{AUTH}/{GITLAB}", json={"credentials": {"access_token": "glpat-parity", "gitlab_url": f"{FAKE}/gitlab"},
                                     "name": "GitLab giả"}, **E)
    time.sleep(APART)  # the OAuth callback below adds a second GitLab credential
    items = c.get(f"{AUTH}/{GITLAB}").json()
    listed = items if isinstance(items, list) else (items.get("result") or items.get("data") or [])
    if listed:
        creds["gitlab"] = listed[0].get("id") or listed[0].get("credential_id")
    c.step("auth:gitlab-oauth")
    c.get(f"/console/api/oauth/plugin/{GITLAB}/datasource/get-authorization-url", **E)
    c.post(f"{AUTH}/{GITLAB}/custom-client", json={"client_params": {"client_id": "parity-client", "client_secret": "parity-secret",
                                                                    "gitlab_url": f"{FAKE}/gitlab"}, "enable_oauth_custom_client": True}, **E)
    url = c.get(f"/console/api/oauth/plugin/{GITLAB}/datasource/get-authorization-url", **E)
    c.get(f"{AUTH}/{GITLAB}")
    c.get(f"{AUTH}/list")
    c.step("auth:gitlab-callback")
    c.get(f"/console/api/oauth/plugin/{GITLAB}/datasource/callback", params={"code": "parity-code", "state": "not-a-state"}, **E)
    c.get(f"/console/api/oauth/plugin/{GITLAB}/datasource/callback", **E)
    _ = url
    c.post(f"{AUTH}/{GITLAB}/custom-client", json={"client_params": {}, "enable_oauth_custom_client": False}, **E)
    c.delete(f"{AUTH}/{GITLAB}/custom-client", **E)
    c.delete(f"{AUTH}/{GITLAB}/custom-client", **E)
    c.step("auth:azure")
    c.post(f"{AUTH}/{AZURE}", json={"credentials": {"auth_method": "connection_string", "account_name": "parityacct",
                                                    "connection_string": AZURE_CONNECTION},
                                    "name": "Azure giả"}, **E)
    items = c.get(f"{AUTH}/{AZURE}").json()
    listed = items if isinstance(items, list) else (items.get("result") or items.get("data") or [])
    if listed:
        creds["azure"] = listed[0].get("id") or listed[0].get("credential_id")
    c.step("auth:notion")
    c.get(f"/console/api/oauth/plugin/{NOTION}/datasource/get-authorization-url", **E)
    c.post(f"{AUTH}/{NOTION}/custom-client", json={"client_params": {"client_id": "parity-notion", "client_secret": "parity-notion-secret"},
                                                  "enable_oauth_custom_client": True}, **E)
    c.get(f"/console/api/oauth/plugin/{NOTION}/datasource/get-authorization-url", **E)
    c.delete(f"{AUTH}/{NOTION}/custom-client", **E)
    c.post(f"{AUTH}/unknown/provider/x", json={"credentials": {}}, **E)
    c.get(f"{AUTH}/default-list")
    c.get(f"{AUTH}/list")
    return creds


def datasource_pipeline(c, ctx, datasets: list, creds: dict):
    """A pipeline with one datasource node of each plugin type, run node by node and published."""
    c.step("pipe:create")
    g = Graph()
    pl.local_file_node(g)
    pl.plugin_datasource_node(g, "crawl", "Firecrawl", "langgenius/firecrawl_datasource", "firecrawl", "crawl", "website_crawl", {
        "url": pl.mixed("{{#rag.crawl.url#}}"), "crawl_subpages": pl.constant(True), "limit": pl.constant(2), "max_depth": pl.constant(1),
        "only_main_content": pl.constant(True)})
    pl.plugin_datasource_node(g, "gitlab", "GitLab", "langgenius/gitlab_datasource", "gitlab", "gitlab", "online_document")
    pl.plugin_datasource_node(g, "azure", "Azure Blob", "langgenius/azure_blob_datasource", "azure_blob", "azure_blob", "online_drive")
    g.node("files", "variable-aggregator", "Files", output_type="file", variables=[["file", "file"], ["azure", "file"]])
    g.node("extract", "document-extractor", "Doc Extractor", is_array_file=False, variable_selector=["files", "output"])
    g.node("text", "variable-aggregator", "Text", output_type="string",
           variables=[["extract", "text"], ["crawl", "content"], ["gitlab", "content"]])
    pl.general_chunker(g, "chunk", "{{#text.output#}}")
    pl.knowledge_node(g, "kb", "chunk")
    g.chain("file", "files")
    g.chain("azure", "files")
    g.chain("files", "extract", "text")
    g.chain("crawl", "text")
    g.chain("gitlab", "text")
    g.chain("text", "chunk", "kb")
    variables = pl.shared_vars() + [pl.node_var("crawl", "url", "URL", default=CRAWL_URL)]
    made = c.post(f"{R}/pipeline/dataset", json={"yaml_content": pl.dsl(f"parity zb {ctx.nonce}", g.build(), variables)}).json()
    datasets.append(made["dataset_id"])
    P = f"{R}/pipelines/{made['pipeline_id']}"
    c.get(f"{P}/workflows/draft")
    c.step("pipe:parameters")
    for node in ("crawl", "gitlab", "azure", "shared"):
        c.get(f"{P}/workflows/draft/pre-processing/parameters", params={"node_id": node}, **E)
        c.get(f"{P}/workflows/draft/processing/parameters", params={"node_id": node}, **E)
    c.get(f"{R}/pipelines/datasource-plugins")
    c.step("pipe:crawl")
    time.sleep(APART)
    crawl = c.post(f"{P}/workflows/draft/datasource/nodes/crawl/run",
                   json={"inputs": {"url": CRAWL_URL}, "datasource_type": "website_crawl", "credential_id": creds.get("firecrawl")}, **E)
    c.step("pipe:gitlab")
    time.sleep(APART)
    pages = c.post(f"{P}/workflows/draft/datasource/nodes/gitlab/run",
                   json={"inputs": {}, "datasource_type": "online_document", "credential_id": creds.get("gitlab")}, **E)
    c.step("pipe:azure")
    time.sleep(APART)
    c.post(f"{P}/workflows/draft/datasource/nodes/azure/run",
           json={"inputs": {"prefix": "", "bucket": None, "max_keys": 20, "next_page_parameters": {}}, "datasource_type": "online_drive",
                 "credential_id": creds.get("azure")}, **E)
    listed = c.post(f"{P}/workflows/draft/datasource/nodes/azure/run",
                    json={"inputs": {"prefix": "thu-tuc/", "bucket": "ho-so", "max_keys": 20, "next_page_parameters": {}},
                          "datasource_type": "online_drive", "credential_id": creds.get("azure")}, **E)
    c.post(f"{P}/workflows/draft/datasource/nodes/azure/run",
           json={"inputs": {}, "datasource_type": "online_drive", "credential_id": "00000000-0000-0000-0000-000000000000"}, **E)
    c.step("pipe:variables-inspect")
    web_info = _first_crawl_item(crawl)
    page = _first_page(pages)
    if web_info:
        c.post(f"{P}/workflows/draft/datasource/variables-inspect",
               json={"datasource_type": "website_crawl", "datasource_info": web_info, "start_node_id": "crawl", "start_node_title": "Firecrawl"},
               **E)
    if page:
        c.post(f"{P}/workflows/draft/datasource/variables-inspect",
               json={"datasource_type": "online_document", "datasource_info": {**page, "credential_id": creds.get("gitlab")},
                     "start_node_id": "gitlab", "start_node_title": "GitLab"}, **E)
    drive_info = _first_drive_file(listed, creds.get("azure"))
    if drive_info:
        c.post(f"{P}/workflows/draft/datasource/variables-inspect",
               json={"datasource_type": "online_drive", "datasource_info": drive_info, "start_node_id": "azure",
                     "start_node_title": "Azure Blob"}, **E)
    c.step("pipe:draft-run")
    for start, kind, info in (("crawl", "website_crawl", web_info), ("gitlab", "online_document", page and {**page, "credential_id": creds.get("gitlab")}),
                              ("azure", "online_drive", drive_info)):
        if not info:
            continue
        time.sleep(APART)
        c.post(f"{P}/workflows/draft/run", json=pl.run_body([info], start=start, datasource_type=kind,
                                                            inputs={"delimiter": "\\n\\n", "max_length": 400, "url": CRAWL_URL}), **E)
    c.step("pipe:publish")
    time.sleep(APART)
    c.post(f"{P}/workflows/publish", json={})
    c.step("pipe:published")
    for node, kind in (("crawl", "website_crawl"), ("gitlab", "online_document")):
        time.sleep(APART)
        c.post(f"{P}/workflows/published/datasource/nodes/{node}/run",
               json={"inputs": {"url": CRAWL_URL}, "datasource_type": kind, "credential_id": creds.get(node if node != "crawl" else "firecrawl")},
               **E)
    if page:
        c.post(f"{P}/workflows/published/datasource/nodes/gitlab/preview",
               json={"inputs": {}, "datasource_type": "online_document", "datasource_info": {**page, "credential_id": creds.get("gitlab")},
                     "credential_id": creds.get("gitlab")}, **E)
    c.step("pipe:documents")
    infos = [(start, kind, info) for start, kind, info in (("crawl", "website_crawl", web_info),
                                                           ("gitlab", "online_document", page and {**page, "credential_id": creds.get("gitlab")}),
                                                           ("azure", "online_drive", drive_info)) if info]
    for start, kind, info in infos:
        time.sleep(APART)
        c.post(f"{P}/workflows/published/run", json=pl.run_body([info], start=start, datasource_type=kind, is_preview=False,
                                                                response_mode="blocking",
                                                                inputs={"delimiter": "\\n\\n", "max_length": 400, "url": CRAWL_URL}), **E)
    c.poll(f"{D}/{made['dataset_id']}/documents", lambda d: d.get("data") and all(x.get("indexing_status") in ("completed", "error")
                                                                                 for x in d["data"]),
           params={"page": 1, "limit": 20}, interval=3)
    c.state("datasource-documents", datasets=[made["dataset_id"]])
    docs = c.get(f"{D}/{made['dataset_id']}/documents", params={"page": 1, "limit": 20}).json()["data"]
    for doc in docs:
        c.get(f"{D}/{made['dataset_id']}/documents/{doc['id']}/pipeline-execution-log", **E)
    c.step("pipe:service-api")
    key = c.post(f"{D}/api-keys").json()
    auth = {"Authorization": f"Bearer {key['token']}"}
    try:
        V = f"/v1/datasets/{made['dataset_id']}/pipeline"
        c.get(f"{V}/datasource-plugins", headers=auth, csrf=False, **E)
        c.get(f"{V}/datasource-plugins", params={"is_published": "false"}, headers=auth, csrf=False, **E)
        time.sleep(APART)
        c.post(f"{V}/datasource/nodes/gitlab/run", json={"inputs": {}, "datasource_type": "online_document", "is_published": True,
                                                         "credential_id": creds.get("gitlab")}, headers=auth, csrf=False, **E)
        time.sleep(APART)
        c.post(f"{V}/datasource/nodes/crawl/run", json={"inputs": {"url": CRAWL_URL}, "datasource_type": "website_crawl",
                                                        "is_published": False, "credential_id": creds.get("firecrawl")},
               headers=auth, csrf=False, **E)
    finally:
        c.delete(f"{D}/api-keys/{key['id']}")


def _first_crawl_item(resp) -> dict | None:
    if resp is None or resp.status_code != 200:
        return None
    for event in wf.sse_events(resp):
        data = event.get("data") if isinstance(event.get("data"), (dict, list)) else None
        items = None
        if isinstance(data, list):
            items = data
        elif isinstance(event.get("data"), dict):
            items = event["data"].get("web_info_list")
        if event.get("event") == "datasource_completed" and isinstance(event.get("data"), list):
            items = event["data"]
        if items:
            first = items[0]
            return {k: first.get(k) for k in ("source_url", "content", "title", "description")}
    return None


def _credential_ids(resp) -> list[str]:
    try:
        data = resp.json()
    except ValueError:
        return []
    listed = data if isinstance(data, list) else (data.get("result") or [])
    return [i.get("id") for i in listed if isinstance(i, dict) and i.get("id")]


def _first_drive_file(resp, credential_id) -> dict | None:
    """The first file a browse of the online drive listed, as the add-documents screen sends it: the
    file id includes its container ("ho-so/thu-tuc/cap-gplx.txt")."""
    if resp is None or resp.status_code != 200:
        return None
    for event in wf.sse_events(resp):
        data = event.get("data")
        if event.get("event") == "datasource_completed" and isinstance(data, list) and data:
            bucket = data[0].get("bucket")
            for item in data[0].get("files") or []:
                if item.get("type") == "file":
                    return {"id": item["id"], "name": item["name"], "type": "file", "bucket": bucket, "credential_id": credential_id}
    return None


def _first_page(resp) -> dict | None:
    if resp is None or resp.status_code != 200:
        return None
    for event in wf.sse_events(resp):
        data = event.get("data")
        if event.get("event") == "datasource_completed" and isinstance(data, list) and data:
            workspace = data[0]
            pages = workspace.get("pages") or []
            readme = next((p for p in pages if p.get("type") == "file"), pages[0] if pages else None)
            if readme:
                return {"workspace_id": workspace.get("workspace_id"), "page": {
                    "page_id": readme["page_id"], "type": readme.get("type"), "page_name": readme.get("page_name"),
                    "last_edited_time": readme.get("last_edited_time"), "page_icon": readme.get("page_icon")}}
    return None


def run(c, ctx):
    toolsteps.prepare_b(c, ctx, packages=(pl.GENERAL_PACKAGE, FIRECRAWL_PACKAGE, GITLAB_PACKAGE, AZURE_PACKAGE, NOTION_PACKAGE))
    datasets: list[str] = []
    try:
        creds = plugin_credentials(c, ctx)
        classic_website(c, ctx, datasets)  # Dify's own crawl reads the Firecrawl plugin credential
        notion_classic(c, ctx, datasets)
        datasource_pipeline(c, ctx, datasets, creds)
    finally:
        c.step("delete:datasets")
        for ds in datasets:
            c.delete(f"{D}/{ds}", expect=(200, 204, 404))
        c.step("delete:credentials")
        for provider in (FIRECRAWL, GITLAB, AZURE, NOTION):
            items = c.get(f"{AUTH}/{provider}", **E)
            try:
                listed = items.json() if isinstance(items.json(), list) else (items.json().get("result") or [])
            except ValueError:
                listed = []
            for item in listed:
                if isinstance(item, dict) and item.get("id"):
                    c.post(f"{AUTH}/{provider}/delete", json={"credential_id": item["id"]}, **E)
        toolsteps.cleanup_b(c)
