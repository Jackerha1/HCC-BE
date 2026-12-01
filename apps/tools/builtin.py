"""The four tool providers built into the backend: audio, code, time, webscraper.

Provider names, tool names, parameter names, types, forms, required flags, defaults and option values
are the contract other parts of the system depend on (DSL tool nodes, agent configs) [Hợp đồng]. The
labels, descriptions and icons here are HCC-BE's own wording and pictures; Dify's are not copied
(clean-room rule). The parity harness compares those fields for presence only (normalize-rules.yaml,
own_content)."""

from dataclasses import dataclass, field

LOCALES = ("en_US", "ja_JP", "pt_BR", "zh_Hans")
AUTHOR = "HCC"


def i18n(text: str) -> dict:
    return {locale: text for locale in LOCALES}


def param(name: str, kind: str, form: str, required: bool, label: str, help_text: str, *, default=None, options=(),
          llm: str | None = None) -> dict:
    """A tool parameter in the shape the console reads [Hợp đồng: field names]."""
    return {
        "auto_generate": None, "default": default, "form": form, "human_description": i18n(help_text), "input_schema": None,
        "label": i18n(label), "llm_description": llm if form == "llm" else None, "max": None, "min": None, "multiple": False,
        "name": name, "options": [{"icon": None, "label": i18n(value), "value": value} for value in options], "placeholder": None,
        "precision": None, "required": required, "scope": None, "template": None, "type": kind,
    }


@dataclass
class BuiltinTool:
    name: str
    label: str
    description: str
    parameters: list
    labels: list = field(default_factory=list)


@dataclass
class BuiltinProvider:
    name: str
    label: str
    description: str
    labels: list
    tools: list
    icon_color: str


TIMEZONES = ["UTC", "America/New_York", "America/Los_Angeles", "America/Chicago", "America/Sao_Paulo", "Asia/Shanghai",
             "Asia/Ho_Chi_Minh", "Asia/Tokyo", "Asia/Dubai", "Asia/Kolkata", "Asia/Seoul", "Asia/Singapore", "Europe/London",
             "Europe/Berlin", "Europe/Moscow", "Australia/Sydney", "Pacific/Auckland", "Africa/Cairo"]
DEFAULT_USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/100.0.1000.0 Safari/537.36")

TIME = BuiltinProvider("time", "Time", "Clock and calendar helpers: current time, weekdays, time zones.", ["utilities"], [
    BuiltinTool("current_time", "Now", "Gives the current date and time.", [
        param("format", "string", "form", False, "Output format", "strftime pattern of the answer.", default="%Y-%m-%d %H:%M:%S"),
        param("timezone", "select", "form", False, "Time zone", "Zone the time is shown in.", default="UTC", options=TIMEZONES),
    ]),
    BuiltinTool("timezone_conversion", "Change time zone", "Shows a moment of one time zone in another.", [
        param("current_time", "string", "llm", True, "Moment", "Date and time as YYYY-MM-DD HH:MM:SS.",
              llm="date and time to convert, written YYYY-MM-DD HH:MM:SS"),
        param("current_timezone", "string", "llm", True, "From zone", "Zone of the given moment.", default="Asia/Shanghai",
              llm="IANA time zone of the given moment"),
        param("target_timezone", "string", "llm", True, "To zone", "Zone to show the moment in.", default="Asia/Tokyo",
              llm="IANA time zone to convert to"),
    ]),
    BuiltinTool("timestamp_to_localtime", "Timestamp to date", "Turns a Unix timestamp into a local date and time.", [
        param("timestamp", "number", "llm", True, "Timestamp", "Seconds since 1970-01-01 UTC.", llm="Unix timestamp in seconds"),
        param("timezone", "string", "llm", False, "Time zone", "Zone of the answer.", default="Asia/Shanghai",
              llm="IANA time zone of the answer"),
    ]),
    BuiltinTool("weekday", "Day of week", "Names the day of the week of a calendar date.", [
        param("year", "number", "llm", True, "Year", "Year of the date.", llm="year of the date"),
        param("month", "number", "llm", True, "Month", "Month of the date, 1 to 12.", llm="month of the date, 1 to 12"),
        param("day", "number", "llm", True, "Day", "Day of the month.", llm="day of the month"),
    ]),
    BuiltinTool("localtime_to_timestamp", "Date to timestamp", "Turns a local date and time into a Unix timestamp.", [
        param("localtime", "string", "llm", True, "Local time", "Date and time as YYYY-MM-DD HH:MM:SS.",
              llm="local date and time, written YYYY-MM-DD HH:MM:SS"),
        param("timezone", "string", "llm", False, "Time zone", "Zone of the given time.", default="Asia/Shanghai",
              llm="IANA time zone of the given time"),
    ]),
], "#2E90FA")

CODE = BuiltinProvider("code", "Code", "Runs a short program in the sandbox and returns what it printed.", ["productivity"], [
    BuiltinTool("simple_code", "Run code", "Runs Python 3 or JavaScript and returns its output.", [
        param("language", "string", "llm", True, "Language", "Language of the program.", options=["python3", "javascript"],
              llm="language of the program: python3 or javascript"),
        param("code", "string", "llm", True, "Program", "Source code to run.", llm="program to run; no network or file access"),
    ]),
], "#12B76A")

WEBSCRAPER = BuiltinProvider("webscraper", "Web page reader", "Fetches a web page and returns its text.", ["productivity"], [
    BuiltinTool("webscraper", "Read page", "Downloads a page and extracts its readable text.", [
        param("url", "string", "llm", True, "Address", "Page to read.", llm="address of the page to read"),
        param("user_agent", "string", "form", False, "User agent", "User-Agent header sent with the request.",
              default=DEFAULT_USER_AGENT),
        param("generate_summary", "boolean", "form", False, "Summarise", "Ask the model for a summary of the text.", default="false",
              options=["true", "false"]),
    ]),
], "#F79009")

AUDIO = BuiltinProvider("audio", "Speech", "Turns text into speech and speech into text with the workspace models.", ["utilities"], [
    BuiltinTool("tts", "Text to speech", "Reads a text aloud into an audio file.", [
        param("text", "string", "llm", True, "Text", "Text to read aloud.", llm="text to turn into speech"),
        param("model", "select", "form", True, "Model", "Speech model of the workspace."),
    ]),
    BuiltinTool("asr", "Speech to text", "Writes down what an audio file says.", [
        param("audio_file", "file", "llm", True, "Audio", "Recording to transcribe.", llm="audio file to transcribe"),
        param("model", "select", "form", True, "Model", "Transcription model of the workspace."),
    ]),
], "#7A5AF8")

PROVIDERS = {p.name: p for p in (AUDIO, CODE, TIME, WEBSCRAPER)}


def icon_svg(provider: BuiltinProvider) -> str:
    """HCC-BE's own provider icon: a rounded square in the provider colour with its initial."""
    initial = provider.label[:1].upper()
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
            f'<rect width="24" height="24" rx="6" fill="{provider.icon_color}"/>'
            f'<text x="12" y="16.5" font-family="sans-serif" font-size="12" font-weight="600" fill="#fff" '
            f'text-anchor="middle">{initial}</text></svg>')


def tool_entity(provider: BuiltinProvider, tool: BuiltinTool) -> dict:
    return {"author": AUTHOR, "description": i18n(tool.description), "label": i18n(tool.label), "labels": list(provider.labels),
            "name": tool.name, "output_schema": {}, "parameters": [dict(p) for p in tool.parameters]}


def provider_entity(provider: BuiltinProvider, with_tools: bool = False) -> dict:
    """A built-in provider in the provider lists [Hợp đồng: field names]."""
    return {
        "allow_delete": False, "author": AUTHOR, "description": i18n(provider.description),
        "icon": f"/console/api/workspaces/current/tool-provider/builtin/{provider.name}/icon", "icon_dark": "", "id": provider.name,
        "is_team_authorization": True, "label": i18n(provider.label), "labels": list(provider.labels), "name": provider.name,
        "plugin_id": None, "plugin_unique_identifier": "", "team_credentials": {},
        "tools": [tool_entity(provider, t) for t in provider.tools] if with_tools else [], "type": "builtin",
    }
