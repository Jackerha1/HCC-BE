"""HCC's agent backend: runs agents for HCC-BE [Hợp đồng: API observed between Dify 1.20.0 and its agent backend].

HCC-BE binds workspaces and starts runs here; a run is a pydantic-ai agent whose model is reached through HCC-BE's inner
API, whose shell tools run in the agent sandbox and whose other tools (Dify tools, knowledge search) call HCC-BE back.
Run events go to a Redis stream that HCC-BE reads as server-sent events.
"""
