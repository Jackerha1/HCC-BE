"""Code execution through the sandbox service (POST <CODE_EXECUTION_ENDPOINT>/v1/sandbox/run).

The request the sandbox receives is part of the contract with it: the user's code wrapped in a small
runner that decodes the inputs (base64 of compact JSON), calls `main` and prints the result between
<<RESULT>> markers. Jinja2 templates are sent as Python 3 code that renders the template in a
sandboxed Jinja2 environment. Wrappers, preload and flags are written so that the sandbox gets the
same program text as from Dify 1.20.0 (compared by the parity harness on the api->sandbox side).
"""

import json
import re
from base64 import b64encode
from collections.abc import Mapping
from typing import Any

import httpx
from django.conf import settings
from graphon.nodes.code.entities import CodeLanguage
from graphon.template_rendering import Jinja2TemplateRenderer, TemplateRenderError
from graphon.variables.utils import dumps_with_segments

RESULT = "<<RESULT>>"
_SCIENTIFIC = re.compile(r"^-?\d+\.?\d*e[+-]\d+$", re.IGNORECASE)

PYTHON_RUNNER = """{code}

import json
from base64 import b64decode

# decode and prepare input dict
inputs_obj = json.loads(b64decode('{inputs}').decode('utf-8'))

# execute main function
output_obj = main(**inputs_obj)

# convert output to json and print
output_json = json.dumps(output_obj, indent=4)
result = f'''<<RESULT>>{{output_json}}<<RESULT>>'''
print(result)
"""

NODEJS_RUNNER = """{code}

// decode and prepare input object
var inputs_obj = JSON.parse(Buffer.from('{inputs}', 'base64').toString('utf-8'))

// execute main function
var output_obj = main(inputs_obj)

// convert output to json and print
var output_json = JSON.stringify(output_obj)
var result = `<<RESULT>>${{output_json}}<<RESULT>>`
console.log(result)
"""

JINJA2_RUNNER = """
import json
from base64 import b64decode
from jinja2.sandbox import SandboxedEnvironment

# declare main function
def main(**inputs):
    # Decode base64-encoded template to handle special characters safely
    template_code = b64decode('{template}').decode('utf-8')
    env = SandboxedEnvironment()
    template = env.from_string(template_code)
    return template.render(**inputs)

# decode and prepare input dict
inputs_obj = json.loads(b64decode('{inputs}').decode('utf-8'))

# execute main function
output = main(**inputs_obj)

# convert output and print
result = f'''<<RESULT>>{{output}}<<RESULT>>'''
print(result)

"""

JINJA2_PRELOAD = """
from jinja2.sandbox import SandboxedEnvironment
from base64 import b64decode

def _jinja2_preload_():
    # prepare jinja2 sandboxed environment, load template and render
    env = SandboxedEnvironment()
    template = env.from_string('{{s}}')
    template.render(s='a')

if __name__ == '__main__':
    _jinja2_preload_()

"""


class CodeExecutionError(Exception):
    """The sandbox could not run the code, or the code failed (the message is what the node shows)."""


def _b64(text: str) -> str:
    return b64encode(text.encode("utf-8")).decode("utf-8")


def _inputs(inputs: Mapping[str, Any]) -> str:
    return _b64(dumps_with_segments(inputs))


_client: httpx.Client | None = None


def _http() -> httpx.Client:
    global _client
    if _client is None:
        limits = httpx.Limits(max_connections=settings.CODE_EXECUTION_POOL_MAX_CONNECTIONS,
                              max_keepalive_connections=settings.CODE_EXECUTION_POOL_MAX_KEEPALIVE_CONNECTIONS,
                              keepalive_expiry=settings.CODE_EXECUTION_POOL_KEEPALIVE_EXPIRY)
        _client = httpx.Client(limits=limits, verify=settings.CODE_EXECUTION_SSL_VERIFY)
    return _client


def run(language: str, code: str, preload: str = "") -> str:
    """Send a program to the sandbox and return its stdout."""
    timeout = httpx.Timeout(connect=settings.CODE_EXECUTION_CONNECT_TIMEOUT, read=settings.CODE_EXECUTION_READ_TIMEOUT,
                            write=settings.CODE_EXECUTION_WRITE_TIMEOUT, pool=None)
    url = settings.CODE_EXECUTION_ENDPOINT.rstrip("/") + "/v1/sandbox/run"
    payload = {"language": language, "code": code, "preload": preload, "enable_network": True}
    try:
        resp = _http().post(url, json=payload, headers={"X-Api-Key": settings.CODE_EXECUTION_API_KEY}, timeout=timeout)
    except Exception as exc:
        raise CodeExecutionError("Failed to execute code, which is likely a network issue, please check if the sandbox service is "
                                 f"running. ( Error: {exc} )") from exc
    if resp.status_code == 503:
        raise CodeExecutionError("Code execution service is unavailable")
    if resp.status_code != 200:
        raise CodeExecutionError(
            f"Failed to execute code, got status code {resp.status_code}, please check if the sandbox service is running"
        )
    try:
        body = resp.json()
    except ValueError as exc:
        raise CodeExecutionError("Failed to parse response") from exc
    if body.get("code") != 0:
        raise CodeExecutionError(f"Got error code: {body.get('code')}. Got error msg: {body.get('message')}")
    data = body.get("data") or {}
    if data.get("error"):
        raise CodeExecutionError(str(data["error"]))
    return data.get("stdout") or ""


def _result(stdout: str) -> str:
    match = re.search(rf"{RESULT}(.*){RESULT}", stdout, re.DOTALL)
    if not match:
        raise CodeExecutionError(f"Failed to parse result: no result tag found in response. Response: {stdout[:200]}...")
    return match.group(1)


def _post_process(value: Any) -> Any:
    if isinstance(value, str) and _SCIENTIFIC.match(value):
        try:
            return float(value)
        except ValueError:
            return value
    if isinstance(value, dict):
        return {k: _post_process(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_post_process(v) for v in value]
    return value


class SandboxCodeExecutor:
    """graphon's code executor port for the code node."""

    def execute(self, *, language: CodeLanguage, code: str, inputs: Mapping[str, Any]) -> Mapping[str, Any]:
        if language == CodeLanguage.PYTHON3:
            stdout = run("python3", PYTHON_RUNNER.format(code=code, inputs=_inputs(inputs)))
        elif language == CodeLanguage.JAVASCRIPT:
            stdout = run("nodejs", NODEJS_RUNNER.format(code=code, inputs=_inputs(inputs)))
        else:
            raise CodeExecutionError(f"Unsupported language {language}")
        try:
            result = json.loads(_result(stdout))
        except json.JSONDecodeError as exc:
            raise CodeExecutionError(f"Failed to parse JSON response: {exc}.") from exc
        if not isinstance(result, dict):
            raise CodeExecutionError(f"Result must be a dict, got {type(result).__name__}")
        return _post_process(result)

    def is_execution_error(self, error: Exception) -> bool:
        return isinstance(error, CodeExecutionError)


class SandboxJinja2Renderer(Jinja2TemplateRenderer):
    """Renders template-transform templates in the sandbox (as Dify does: Jinja2 code is sent as Python 3)."""

    def render_template(self, template: str, variables: Mapping[str, Any]) -> str:
        code = JINJA2_RUNNER.format(template=_b64(template), inputs=_inputs(variables))
        try:
            return _result(run("python3", code, JINJA2_PRELOAD))
        except CodeExecutionError as exc:
            raise TemplateRenderError(str(exc)) from exc
