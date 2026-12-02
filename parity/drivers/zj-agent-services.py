"""Flow (zj): the agent sandbox's job and snapshot API and the agent backend's run status and event pages, called
directly (routes Dify's own components do not call in the other flows) through the service probes of
paritylib/services.py. No workspace data is used."""

from paritylib import jobs, toolsteps

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}


def run(c, ctx):
    from paritylib.flowsteps import login_b

    login_b(c, ctx)
    c.step("sandbox-jobs")
    c.state("svc:sandbox-jobs", service="sandbox-jobs")
    c.step("sandbox-snapshot")
    c.state("svc:sandbox-snapshot", service="sandbox-snapshot")
    c.step("run-events")
    c.state("svc:run-events", service="run-events")
