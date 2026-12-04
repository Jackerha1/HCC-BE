"""web-canvas-tools-agents: tool, MCP and agent nodes on the canvas (spec-05f §7).

A built-in tool node (CurrentTime, its parameters), an MCP tool node (the fake MCP server's tool), the agent node of an
agent strategy (it comes with the workflow's DSL: the picker only offers the new agent; its panel: strategy, model,
tools, instruction, query, maximum iterations) and the new agent node (Agent beta, Start from Scratch: an agent that lives
only in the node, its composer: prompt, a tool; the node's panel).

Prepared after signing in (not recorded): the model-proxy's scripted canvas model as the default LLM; the agent strategy
plugin langgenius/agent from HCC/plugin-packages; an MCP server of the fake MCP service with its tools; a workflow app
imported from DSL: User Input -> Agent (strategy FunctionCalling, the canvas model) -> Output.
"""

import re
import textwrap

from paritylib import webcanvas as cv
from paritylib import webseed
from paritylib.toolsteps import AGENT_PACKAGE

APP = "Tool và agent"
DSL = textwrap.dedent("""\
    app:
      description: ''
      icon: 🧰
      icon_background: '#E0F2FE'
      mode: workflow
      name: {name}
      use_icon_as_answer_icon: false
    dependencies: []
    kind: app
    version: 0.7.0
    workflow:
      conversation_variables: []
      environment_variables: []
      features: {{}}
      graph:
        edges:
        - {{data: {{sourceType: start, targetType: agent}}, id: start-agent, source: start, sourceHandle: source, target: agent, targetHandle: target, type: custom}}
        - {{data: {{sourceType: agent, targetType: end}}, id: agent-end, source: agent, sourceHandle: source, target: end, targetHandle: target, type: custom}}
        nodes:
        - data:
            type: start
            title: User Input
            variables:
            - {{variable: cau_hoi, label: Câu hỏi, type: text-input, required: true, max_length: 256, options: []}}
          id: start
          position: {{x: 80, y: 280}}
          type: custom
        - data:
            type: agent
            title: Agent chiến lược
            agent_strategy_provider_name: langgenius/agent/agent
            agent_strategy_name: function_calling
            agent_strategy_label: FunctionCalling
            plugin_unique_identifier: {uid}
            tool_node_version: '2'
            output_schema: null
            agent_parameters:
              model:
                type: constant
                value: {{provider: langgenius/openai_api_compatible/openai_api_compatible, model: parity/canvas-web, model_type: llm, mode: chat, type: model-selector, completion_params: {{temperature: 0.2}}}}
              tools: {{type: constant, value: []}}
              instruction: {{type: constant, value: Bạn là trợ lý giấy phép lái xe.}}
              query: {{type: constant, value: '{{{{#start.cau_hoi#}}}}'}}
              maximum_iterations: {{type: constant, value: 3}}
          id: agent
          position: {{x: 380, y: 280}}
          type: custom
        - data:
            type: end
            title: Output
            outputs:
            - {{variable: tra_loi, value_selector: [agent, text]}}
          id: end
          position: {{x: 680, y: 280}}
          type: custom
    """)


def _tool_picker(w):
    return cv.picker(w).get_by_role("tabpanel", name="Tools")


def _strategies(w):
    """The agent strategy picker: strategies grouped by plugin, a link to the marketplace at its foot."""
    return w.page.get_by_role("dialog").filter(has=w.page.locator('a[href*="plugins/agent-strategy"]'))


def _composer(w):
    return w.page.get_by_role("dialog", name=re.compile("^Workflow Agent"))


def run(w, ctx):
    page = w.page
    w.login()
    webseed.canvas_model(w)
    webseed.install_package(w, AGENT_PACKAGE)
    webseed.mcp_provider(w)
    plugins = w.seed("GET", "/console/api/workspaces/current/plugin/list?page=1&page_size=100")["plugins"]
    uid = next(p["plugin_unique_identifier"] for p in plugins if p["plugin_id"] == "langgenius/agent")
    app_id = w.seed("POST", "/console/api/apps/imports",
                    json={"mode": "yaml-content", "yaml_content": DSL.format(name=APP, uid=uid)})["app_id"]

    with w.step("open"):
        w.goto(f"/app/{app_id}/workflow")
        cv.node(w, "Output").wait_for()

    # ---- the agent node of an agent strategy (from the DSL)
    with w.step("agent1:open"):
        cv.node(w, "Agent chiến lược").click()
        cv.panel(w, "Agent chiến lược").wait_for()
    w.shot("agent-strategy-node")
    with w.step("agent1:strategy-open"):
        cv.settings(w, "Agent chiến lược").get_by_text("FunctionCalling", exact=True).click()
        strategies = _strategies(w)
        strategies.get_by_role("button", name="Agent", exact=True).click()  # the strategies of the plugin
        strategies.get_by_text("ReAct", exact=True).wait_for()
    w.shot("agent-strategies")
    with cv.edit(w, "agent1:strategy"):
        _strategies(w).get_by_text("ReAct", exact=True).click()
        cv.settings(w, "Agent chiến lược").get_by_text("ReAct", exact=True).wait_for()
    with cv.edit(w, "agent1:tool"):
        cv.settings(w, "Agent chiến lược").get_by_role("button", name="Add tool").click()
        page.get_by_role("button", name="Select a tool...").click()  # the "Add tool" box: a tool and its description
        tools = page.get_by_role("dialog").filter(has=page.get_by_role("searchbox", name="Search integrations...")).last
        tools.get_by_role("button", name="CurrentTime Dify").wait_for()
        page.wait_for_timeout(1000)  # the list renders again once its icons and featured tools have loaded
        tools.get_by_role("button", name="CurrentTime Dify").click()
        tools.get_by_role("button", name="Current Time", exact=True).click()
        page.keyboard.press("Escape")
    with cv.edit(w, "agent1:iterations"):
        cv.settings(w, "Agent chiến lược").get_by_role("textbox", name="Maximum Iterations").fill("5")
    with w.step("agent1:close"):
        cv.close_panel(w)

    # ---- a built-in tool node
    with w.step("tool:picker"):
        cv.canvas(w).locator(f'[data-nodeid="agent"][data-handlepos="right"]').click()
        cv.picker(w).get_by_role("tab", name="Tools").click()
        _tool_picker(w).get_by_role("button", name="CurrentTime Dify").wait_for()
        page.wait_for_timeout(1000)
    w.shot("tool-picker")
    with cv.edit(w, "tool:add"):
        _tool_picker(w).get_by_role("button", name="CurrentTime Dify").click()
        _tool_picker(w).get_by_role("button", name="Current Time", exact=True).click()
        cv.panel(w, "Current Time").wait_for()
    w.shot("tool-node")
    with w.step("tool:close"):
        cv.close_panel(w)

    # ---- an MCP tool node
    with w.step("mcp:picker"):
        cv.canvas(w).locator(f'[data-nodeid="{cv.node_id(w, "Current Time")}"][data-handlepos="right"]').click()
        cv.picker(w).get_by_role("tab", name="Tools").click()
        _tool_picker(w).get_by_role("button", name="MCP", exact=True).click()
        _tool_picker(w).get_by_role("button", name=re.compile("^MCP thử")).first.click()
    w.shot("mcp-picker")
    with cv.edit(w, "mcp:add"):
        _tool_picker(w).get_by_role("button", name="echo", exact=True).click()
        cv.panel(w, "echo").wait_for()
    w.shot("mcp-node")
    with cv.edit(w, "mcp:param"):
        cv.settings(w, "echo").get_by_role("textbox").first.click(force=True)  # under its placeholder
        page.keyboard.type("Hỏi: ")
        cv.type_variable(w, "cau_hoi string")
    with w.step("mcp:close"):
        cv.close_panel(w)

    # ---- the new agent node: an agent that lives only in this node, its composer
    with cv.edit(w, "agent2:add"):
        cv.canvas(w).locator(f'[data-nodeid="{cv.node_id(w, "echo")}"][data-handlepos="right"]').click()
        cv.picker(w).get_by_role("button", name="Agent beta").hover()
        page.get_by_role("menuitem", name="Start from Scratch").click()
        _composer(w).wait_for()
    w.shot("agent-composer")
    with w.step("agent2:prompt"):
        _composer(w).get_by_role("textbox", name="Prompt").click()
        page.keyboard.type("Bạn là trợ lý tra cứu giấy phép lái xe.")
        w.wait_request("PUT", "*/agent-composer")
    with w.step("agent2:tool"):
        _composer(w).get_by_role("button", name="Add tool").click()
        tools = page.get_by_role("dialog").filter(has=page.get_by_role("searchbox", name="Search integrations...")).last
        tools.get_by_role("button", name="CurrentTime Dify").wait_for()
        page.wait_for_timeout(1000)
        tools.get_by_role("button", name="CurrentTime Dify").click()
        tools.get_by_role("button", name="Current Time", exact=True).click()
        page.keyboard.press("Escape")
        w.wait_request("PUT", "*/agent-composer")
    w.shot("agent-composer-tool")
    # Escape closed the tool list and the composer: the node's panel is left (agent, task, output routes, tracing)
    w.shot("agent-node")
    with cv.edit(w, "agent2:task"):
        cv.settings(w, "Agent").get_by_role("textbox", name="Agent task").click(force=True)  # a prompt editor
        page.keyboard.type("Trả lời câu hỏi về hồ sơ giấy phép lái xe.")
    with cv.edit(w, "end:fit"):
        cv.close_panel(w)
        cv.zoom(w, "Zoom to Fit")
    w.shot("workflow")
