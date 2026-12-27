"""Translate one Spotlight request into a bounded local Windows action plan."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from taskdive.agents.app_launcher import (
    AppLaunchError,
    DesktopAppResolver,
    catalog_app_aliases,
    is_safe_app_launch_target,
)
from taskdive.agents.desktop_language import (
    ENDING,
    NON_REQUEST,
    POLITE,
    QUESTION,
    DesktopError,
    RejectedCommand,
    correct_command_typos,
    normalize_request,
)
from taskdive.agents.sample_text import sample_request
from taskdive.config import VLMConfig
from taskdive.enclave import PIIEnclave
from taskdive.graph.vlm_client import LlamaServerClient, LlamaServerRunner

STATE = Path(os.environ.get("TASKDIVE_STATE_DIR", Path(__file__).resolve().parents[2] / ".taskdive"))
MODEL = STATE / "models/qwen2.5-3b-instruct-q4_k_m.gguf"
NLP_CONFIG = VLMConfig(
    port=8081,
    model_path=MODEL,
    timeout_seconds=90,
    temperature=0,
    llama_server_bin=STATE / "bin/llama/llama-server.exe",
)
APPS = {
    "notepad": ("notepad", "note pad", "text editor", "np", "notepd"),
    "calculator": ("calculator", "calc", "calci", "calcu"),
    "paint": ("paint", "mspaint", "ms paint"),
    "explorer": ("file explorer", "explorer", "files", "this pc", "file manager"),
    "edge": ("microsoft edge", "edge", "msedge"),
    "chrome": ("google chrome", "chrome", "gchrome"),
    "brave": ("brave", "brave browser"),
    "firefox": ("firefox", "ff"),
    "code": ("visual studio code", "vs code", "vscode", "vsc"),
    "word": ("microsoft word", "word", "ms word", "winword"),
    "excel": ("microsoft excel", "excel", "ms excel", "xl"),
    "powerpoint": ("microsoft powerpoint", "powerpoint", "ms powerpoint", "ppt", "power point"),
}
MENUS = {"file", "edit", "view", "help", "format", "home", "insert", "layout"}


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal[
        "open",
        "switch",
        "close",
        "type",
        "calculate",
        "select_all",
        "copy",
        "undo",
        "redo",
        "new_tab",
        "next_tab",
        "previous_tab",
        "scroll_up",
        "scroll_down",
        "maximize",
        "minimize",
        "restore",
        "snap_left",
        "snap_right",
        "click",
        "unsupported",
    ]
    value: str = Field(max_length=512)


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    steps: list[Action] = Field(min_length=1, max_length=8)


PROMPT = """You translate commands into Windows actions. Only perform explicit requests.
Return {"steps":[{"action":"open","value":"notepad"}]} for open notepad.
For launching an app use open. To focus an existing app use switch.
Only include the named apps. If no app is named act on the current window and skip switch.
maximize -> {"steps":[{"action":"maximize","value":""}]}
minimize -> {"steps":[{"action":"minimize","value":""}]}
copy -> {"steps":[{"action":"copy","value":""}]}
snap right -> {"steps":[{"action":"snap_right","value":""}]}
snap left -> {"steps":[{"action":"snap_left","value":""}]}
click edit -> {"steps":[{"action":"click","value":"edit"}]}
App IDs: notepad, calculator, paint, explorer, edge, chrome, brave, firefox, code (VS Code), word, excel, plus desktop/web apps such as whatsapp, youtube, gmail, spotify, slack, discord, notion.
Use type only for literal text in Notepad. Preserve exact spelling, punctuation and bracket tokens.
Example: open notepad and write Hello world -> {"steps":[{"action":"open","value":"notepad"},{"action":"type","value":"Hello world"}]}
Use calculate for numeric expressions, e.g. calculate 12 plus 6 -> {"steps":[{"action":"calculate","value":"12+6"}]}.
For menus like File, Edit or View use click with the menu label.
The following actions always take empty value: select_all, copy, undo, redo, new_tab, next_tab, previous_tab, scroll_up, scroll_down, maximize, minimize, restore, snap_left, snap_right.
select all and copy -> {"steps":[{"action":"select_all","value":""},{"action":"copy","value":""}]}
maximize notepad -> {"steps":[{"action":"switch","value":"notepad"},{"action":"maximize","value":""}]}
restore calculator -> {"steps":[{"action":"switch","value":"calculator"},{"action":"restore","value":""}]}
open calculator and calculate 7 times 3 -> {"steps":[{"action":"open","value":"calculator"},{"action":"calculate","value":"7*3"}]}
select all -> {"steps":[{"action":"select_all","value":""}]}
move calculator to the right -> {"steps":[{"action":"switch","value":"calculator"},{"action":"snap_right","value":""}]}
open a new tab -> {"steps":[{"action":"new_tab","value":""}]}
undo -> {"steps":[{"action":"undo","value":""}]}
For other requests, questions, negated commands, or any unsupported part use {"steps":[{"action":"unsupported","value":""}]}.
Never invent extra actions or text. Do not provide instructions."""

ACTION_WORDS = {
    "select_all": r"select (?:all|everything)|highlight (?:all|everything)",
    "copy": r"copy",
    "undo": r"undo|revert",
    "redo": r"redo",
    "new_tab": r"new (?:tab|document)|another tab",
    "next_tab": r"next tab|tab (?:to the )?right",
    "previous_tab": r"(?:previous|prior|last) tab|tab (?:to the )?left",
    "scroll_up": r"(?:scroll|page|move) (?:\w+ ){0,3}up",
    "scroll_down": r"(?:scroll|page|move) (?:\w+ ){0,3}down",
    "maximize": r"maximi[sz]e|full ?screen|enlarge",
    "minimize": r"minimi[sz]e|hide",
    "restore": r"restore|unmaximi[sz]e",
    "snap_left": r"(?<!tab )(?<!tab to the )left",
    "snap_right": r"(?<!tab )(?<!tab to the )right",
}


def start_language_server() -> None:
    """Reuse the local NLP server or start the installed CPU model."""
    with LlamaServerClient(NLP_CONFIG) as client:
        health = client.health_check()
        if health.status == "unreachable":
            if not MODEL.is_file():
                raise DesktopError(
                    "Install the Qwen 3B model with setup_laptop.py --download-nlp."
                )
            try:
                binary = LlamaServerRunner(NLP_CONFIG).resolve_binary()
            except FileNotFoundError as exc:
                raise DesktopError(
                    "Missing llama-server. Run the TaskDive setup."
                ) from exc
            process = subprocess.Popen(
                [
                    str(binary),
                    "-m",
                    str(MODEL),
                    "--host",
                    NLP_CONFIG.host,
                    "--port",
                    str(NLP_CONFIG.port),
                    "-c",
                    "2048",
                    "-np",
                    "1",
                    "-ngl",
                    "0",
                    "-t",
                    str(max(1, min(6, (os.cpu_count() or 2) // 2))),
                    "-b",
                    "128",
                    "--no-warmup",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            try:
                process.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                pass
            else:
                raise DesktopError(
                    "llama-server exited at startup. Check available RAM and the installed CPU build."
                )
        elif not health.healthy and health.status not in {"loading", "timeout"}:
            raise DesktopError(
                "Check port 8081. It is not responding as a local llama-server."
            )
        client.wait_until_ready(timeout_seconds=75)
        if not client.serves_configured_model():
            raise DesktopError("Port 8081 is not serving the installed Qwen 3B model.")


_CREATIVE_WRITE_RE = re.compile(
    r"\b(?:about\s+(?:your ?self|ur ?self|yourselves|ai|taskdive)|in\s+\d+\s+words|"
    r"\d+\s+words|essay|poem|story|paragraph|summary|article|blog|notes\s+on|"
    r"explain|describe|introduce\s+(?:your ?self|ur ?self)|"
    r"letter|application|speech|report|script|code|program|function|algorithm|"
    r"recipe|song|lyrics|joke|jokes|quotes|facts|tips|advantages|disadvantages|"
    r"difference\s+between|what\s+is|who\s+is|why\s+is|how\s+to|how\s+does|"
    r"draft|compose|generate|summarize|tell\s+me|give\s+me)\b",
    re.IGNORECASE,
)
_REPEAT_TEXT_RE = re.compile(
    r"^(?:(?P<item>.+?)\s+(?P<count>\d{1,4})\s+times"
    r"(?:\s+(?:on\s+(?:new|separate)\s+lines?|per\s+line|each|in\s+new\s+lines?|with\s+(?:spaces?|commas?)))?|"
    r"(?P<count2>\d{1,4})\s+times\s+(?P<item2>.+?))$",
    re.IGNORECASE,
)


def _expand_repeated_literal(text: str, count_str: str, tail: str = "") -> str:
    count = int(count_str)
    if count < 1 or count > 500:
        raise DesktopError("Repeat count must be between 1 and 500.")
    sep = " " if re.search(r"\bspaces?\b", tail, re.I) else (
        ", " if re.search(r"\bcommas?\b", tail, re.I) else "\n"
    )
    expanded = sep.join([text] * count)
    if len(expanded) > 8192:
        raise DesktopError("Repeated text is too long (maximum 8192 characters).")
    return expanded


def _prepare(command: str, enclave: PIIEnclave) -> tuple[str, str | None]:
    """Keep literal text out of the prompt and out of action matching."""
    if not command or len(command) > 800 or not command.isprintable():
        raise DesktopError("Use a single short line of plain text.")
    literal = re.search(
        r"""\b(?:type(?: out)?|write(?: down)?|insert|enter|jot down|note down|put(?=\s+["“']|\s+.+?\s+(?:in|into) note ?pad\b))\s*:?\s+"""
        r"""(?:"([^"]+)"|“([^”]+)”|'([^']+)'|((?!and |then |an? (?:email|message)\b|["“']).+?)"""
        r"""(?=\s+(?:(?:in|into) (?:(?:a )?(?:new|fresh|blank) )?(?:note ?pad|the text editor|np)\b|(?:and then |and |then )(?:select|copy|switch|open|maximi[sz]e|minimi[sz]e|click|undo|redo|send|save|delete|email)\b)|$))""",
        command,
        re.I,
    )
    token = None
    if literal:
        start, end = literal.span(literal.lastindex)
        raw_literal = command[start:end]
        replace_start, replace_end = start, end
        if literal.lastindex in (1, 2, 3):
            after_quote = literal.end()
            if rep_tail := re.match(
                r"\s+(?P<count>\d{1,4})\s+times(?:\s+(?:on\s+(?:new|separate)\s+lines?|per\s+line|each|in\s+new\s+lines?|with\s+(?:spaces?|commas?)))?",
                command[after_quote:],
                re.I,
            ):
                raw_literal = _expand_repeated_literal(
                    raw_literal, rep_tail.group("count"), rep_tail.group(0)
                )
                replace_start = literal.start(literal.lastindex) - 1
                replace_end = after_quote + rep_tail.end()
        else:
            if rep := _REPEAT_TEXT_RE.fullmatch(raw_literal.strip()):
                item = (rep.group("item") or rep.group("item2")).strip().strip('"\'“”')
                count_str = rep.group("count") or rep.group("count2")
                if not item:
                    raise DesktopError("Specify the text to repeat in Notepad.")
                raw_literal = _expand_repeated_literal(item, count_str, raw_literal)
            elif sample := sample_request(raw_literal):
                raw_literal = sample
            elif _CREATIVE_WRITE_RE.search(raw_literal):
                raise DesktopError("Creative or long-form generation requires Vision AI.")
        if len(raw_literal) > 8192:
            raise DesktopError("Insert at most 8192 characters at a time.")
        token = enclave.vault.tokenize("TEXT", raw_literal)
        command = command[:replace_start] + token + command[replace_end:]
    safe = enclave.sanitize_text(command)
    return normalize_request(safe, token, _available_apps_map(), MENUS, APPS), token


def _expression(value: str, safe: str) -> str:
    """Require the requested numbers and operators, in order, without evaluating code."""

    def normalize(text):
        text = text.lower().translate(str.maketrans("×÷−", "*/-"))
        for operator, words in (
            ("+", "plus"),
            ("-", "minus"),
            ("*", "times|multiplied by|x"),
            ("/", "divided by|over"),
        ):
            text = re.sub(rf"\b(?:{words})\b", operator, text)
        return re.sub(r"(?<=\d)x(?=\d)", "*", text).replace(" ", "")

    expression = normalize(value)
    number = r"[0-9]{1,12}(?:\.[0-9]{1,10})?"
    if not re.fullmatch(rf"{number}(?:[+*/-]{number}){{1,5}}", expression):
        raise DesktopError("Use a simple arithmetic expression, such as 12 + 6.")
    requested = normalize(safe)
    if expression not in requested or re.findall(r"\d+", expression) != re.findall(
        r"\d+", safe
    ):
        raise DesktopError("Couldn’t verify the calculation. Use digits and operators.")
    if re.search(r"/0+(?:\.0+)?(?=[+*/-]|$)", expression):
        raise DesktopError("Division by zero is undefined.")
    return expression


_SKIP_CATALOG_KEYS = frozenset(
    {"write", "whatsapp web", "drive", "calendar", "microsoft teams"}
)


def _available_apps_map() -> dict[str, tuple[str, ...]]:
    merged = dict(APPS)
    taken = {alias for names in merged.values() for alias in names}
    for key, aliases in catalog_app_aliases().items():
        if key in merged or key in _SKIP_CATALOG_KEYS:
            continue
        if any(alias in taken for alias in aliases):
            continue
        merged[key] = aliases
        taken.update(aliases)
    return merged


def _confirm_steps(plan: Plan, safe: str, token: str | None) -> None:
    """Validate every step before handing the first one to the controller."""
    requested = {
        action
        for action, words in ACTION_WORDS.items()
        if re.search(rf"\b(?:{words})\b", safe, re.I)
    }
    if token:
        requested.add("type")
    if re.search(r"\b(?:calculate|compute|evaluate)\b|\d\s*[+*/×÷-]\s*\d", safe, re.I):
        requested.add("calculate")
    if re.search(r"\b(?:click|press|choose)\b", safe, re.I) and (
        not requested or any(re.search(rf"\b{menu}\b", safe, re.I) for menu in MENUS)
    ):
        requested.add("click")
    all_apps = _available_apps_map()
    # Match the longest name once (Google Chrome and Google are separate targets).
    aliases = {name: app for app, names in all_apps.items() for name in names}
    pattern = r"\b(?:" + "|".join(map(re.escape, sorted(aliases, key=len, reverse=True))) + r")\b"
    named = {aliases[name] for name in re.findall(pattern, safe.lower())}
    launch = re.search(
        r"\b(?:open|launch|start|run|bring up|fire up|show)\b", safe, re.I
    )
    targets = []
    operations = set()
    for step in plan.steps:
        value = step.value.strip().lower()
        label = value.replace(" ", "_")
        if step.action == "click" and label in ACTION_WORDS:
            step.action = label
        if step.action == "unsupported":
            raise DesktopError(
                "Unsupported command. Try ‘Open Notepad and type Hello’."
            )
        if step.action in {"open", "switch", "close"}:
            app = value.removesuffix(".exe")
            if not is_safe_app_launch_target(app):
                raise DesktopError("Name the app to open, switch to, or close.")
            step.value = next(
                (key for key, names in all_apps.items() if app == key or app in names),
                "",
            )
            if step.value not in named or step.value in targets:
                raise DesktopError("Name the app to open, switch to, or close.")
            if (
                step.action == "open"
                and not launch
                and safe.lower() not in all_apps[step.value]
            ):
                step.action = "switch"
            targets.append(step.value)
            continue
        if step.action in operations and len(named) < 2:
            raise DesktopError("Try one command at a time.")
        operations.add(step.action)
        if step.action == "type":
            if not token or value.strip("\"'“”") != token.lower():
                raise DesktopError("Specify the exact text to insert in Notepad.")
            step.value = token
        elif step.action == "click":
            if value not in MENUS or not re.search(rf"\b{value}\b", safe, re.I):
                raise DesktopError(
                    "Choose a supported menu, such as File, Edit or View."
                )
            step.value = value
        elif step.action == "calculate":
            step.value = _expression(value, safe)
        elif step.action in ACTION_WORDS:
            if step.action not in requested:
                raise DesktopError(
                    "Couldn’t confirm the requested action. Try rephrasing."
                )
            step.value = ""

    # A small model may omit the switch or the window verb from a two-step plan.
    if len(named) == 1 and not targets and operations:
        app = next(iter(named))
        if operations != {"calculate"}:
            plan.steps.insert(
                0, Action(action="open" if launch else "switch", value=app)
            )
            targets.append(app)
    if len(targets) == 1 and not operations and len(requested) == 1:
        verb = next(iter(requested))
        if verb in {"minimize", "maximize", "restore", "snap_left", "snap_right"}:
            plan.steps.append(Action(action=verb, value=""))
            operations.add(verb)
    if "calculate" in operations:
        targets.append("calculator")
    if requested - operations or named - set(targets) or len(plan.steps) > 8:
        raise DesktopError("Couldn’t confirm every step. Try shorter commands.")
    active_app = None
    for step in plan.steps:
        if step.action in {"open", "switch", "close"}:
            active_app = step.value
        elif step.action == "calculate":
            active_app = "calculator"
        elif named and active_app is None:
            raise DesktopError("Specify the app before the action.")
        elif step.action in {"type", "select_all", "copy", "undo", "redo"} and (
            active_app and active_app != "notepad"
        ):
            raise DesktopError("Text editing is available in Notepad.")


def _compile_library_nlp(safe: str) -> Plan:
    """Compile normalized clauses into a typed Plan using pure Python (0 extra LLMs)."""
    all_apps = _available_apps_map()
    steps: list[Action] = []
    for raw_clause in safe.split(" and "):
        clause = raw_clause.strip()
        lower = clause.lower()
        if lower.startswith("open "):
            steps.append(Action(action="open", value=clause[5:].strip()))
        elif lower.startswith("switch to "):
            steps.append(Action(action="switch", value=clause[10:].strip()))
        elif lower.startswith("close "):
            steps.append(Action(action="close", value=clause[6:].strip()))
        elif re.match(r"^(?:type|write)\s+", lower):
            val = re.sub(r"^(?:type|write)\s+", "", clause, flags=re.I).strip().strip('"\'“”')
            steps.append(Action(action="type", value=val))
        elif lower.startswith("calculate "):
            steps.append(Action(action="calculate", value=clause[10:].strip()))
        elif lower.startswith("click "):
            steps.append(Action(action="click", value=clause[6:].strip()))
        elif lower.replace(" ", "_") in ACTION_WORDS:
            steps.append(Action(action=lower.replace(" ", "_"), value=""))
        elif lower in all_apps:
            steps.append(Action(action="open", value=lower))
        else:
            steps.append(Action(action="unsupported", value=""))
    return Plan(steps=steps)


_DIRECT_OPEN_FILE_RE = re.compile(
    r"^(?:open up|open|launch|start|show me|show|pull up|pop open|fire up|boot up|load|view|go to|hop on|head to)\s+(?P<target>.+)$",
    re.IGNORECASE,
)
_VAGUE_OPEN_TARGETS = frozenset(
    {
        "anything",
        "something",
        "nothing",
        "everything",
        "it",
        "this",
        "that",
        "there",
        "here",
        "one",
        "some",
        "someone",
        "anyone",
        "tab",
        "new tab",
        "a new tab",
        "blank tab",
        "a blank tab",
        "window",
        "menu",
        "app",
        "application",
        "program",
        "file",
        "folder",
        "home",
        "settings",
    }
)
_DIRECT_CLOSE_WINDOW_RE = re.compile(
    r"^(?:close|quit|exit|shut(?: down)?)\s+(?:(?:the|my|this|existing|exisiting|current|currently|open|opened|running|active)\s+)*(?P<target>.+?)(?:\s+(?:app|application|window|program))?$",
    re.IGNORECASE,
)
_FILE_QUERY_HINTS = (
    "pdf",
    "doc",
    "docx",
    "xlsx",
    "xls",
    "csv",
    "txt",
    "pptx",
    "ppt",
    "slides",
    "desktop",
    "downloads",
    "documents",
    "folder",
    "spreadsheet",
    "document",
    "screenshot",
    "image",
    "file",
    "latest",
    "recent",
)


def parse_direct_desktop_action(
    command: str,
    resolver: DesktopAppResolver | None = None,
) -> Action | None:
    """Resolve direct desktop file/folder opens and open-window closes immediately."""
    text = command.strip(" ,.?!").replace("’", "'")
    if not text or len(text) > 200 or not text.isprintable():
        return None
    clean = correct_command_typos(ENDING.sub("", POLITE.sub("", text)).strip())
    lower = clean.lower()
    if (
        not clean
        or QUESTION.search(lower)
        or NON_REQUEST.search(lower)
        or re.search(r"^(?:can|could|may|should) i\b", lower)
        or re.search(r"\b(?:and then|then|and)\b", lower)
    ):
        return None

    open_match = _DIRECT_OPEN_FILE_RE.fullmatch(clean)
    if open_match:
        target = open_match.group("target").strip().strip('"\'“”')
        target_words = set(re.findall(r"[a-z0-9]+", target.lower()))
        has_hint = bool(target_words & set(_FILE_QUERY_HINTS)) or "." in target
        target_norm = target.lower()
        all_apps = _available_apps_map()
        is_known_app = any(
            target_norm == k or target_norm in aliases
            for k, aliases in all_apps.items()
        )
        if (
            not is_known_app
            and target_norm not in _VAGUE_OPEN_TARGETS
            and not re.search(r"\bor\b", target_norm)
            and not re.search(
                r"\b(?:in|on|inside)\s+(?:notepad|np|word|ms word|excel|ms excel|xl|powerpoint|ms powerpoint|ppt|onenote|outlook|microsoft word|microsoft excel|microsoft powerpoint|microsoft onenote|microsoft outlook)\b",
                target_norm,
            )
            and not re.fullmatch(
                r"(?:a |an )?(?:new|fresh|blank|empty)(?: (?:new|fresh|blank|empty))? (?:ppt|pptx|presentation|slide|deck|doc|docx|document|xl|xlsx|workbook|sheet|spreadsheet|tab)",
                target_norm,
            )
            and is_safe_app_launch_target(target)
        ):
            app_resolver = resolver or DesktopAppResolver()
            try:
                res = app_resolver.resolve_file_or_folder_launch(target)
            except AppLaunchError as exc:
                raise RejectedCommand(str(exc)) from exc
            if res is not None:
                return Action(action="open", value=target)
            if has_hint:
                raise RejectedCommand(f"Could not find '{target}' on Desktop.")
            try:
                app_resolver.resolve_launch_plan(target)
            except AppLaunchError:
                pass
            else:
                return Action(action="open", value=target)

    close_match = _DIRECT_CLOSE_WINDOW_RE.fullmatch(clean)
    if close_match:
        target = close_match.group("target").strip().strip('"\'“”')
        if is_safe_app_launch_target(target):
            all_apps = _available_apps_map()
            target_norm = target.lower()
            is_catalog = any(
                target_norm == k or target_norm in aliases
                for k, aliases in all_apps.items()
            )
            if not is_catalog:
                return Action(action="close", value=target)
    return None


def compile_command(
    command: str, client: LlamaServerClient | None, enclave: PIIEnclave
) -> Plan:
    safe, token = _prepare(command.strip(), enclave)
    if client is None:
        plan = _compile_library_nlp(safe)
        _confirm_steps(plan, safe, token)
        return plan

    schema = Plan.model_json_schema()
    if not re.search(r"\b(?:open|switch|close)\b", safe, re.I):
        # Don't even offer a switch to an invented app on current-window requests.
        actions = schema["$defs"]["Action"]["properties"]["action"]["enum"]
        actions.remove("open")
        actions.remove("switch")
        actions.remove("close")
        schema["properties"]["steps"]["maxItems"] = min(8, 1 + safe.count(" and "))
    result = client.infer_vision_json(
        PROMPT, safe, max_tokens=360, response_schema=schema
    )
    try:
        plan = Plan.model_validate(result.parsed)
    except ValidationError as exc:
        raise DesktopError(
            "Couldn’t understand that command. Try a shorter request."
        ) from exc
    _confirm_steps(plan, safe, token)
    return plan
