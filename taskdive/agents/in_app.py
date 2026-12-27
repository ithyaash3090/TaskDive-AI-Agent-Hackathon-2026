"""Keep the task following an app name separate from the launch itself."""

from __future__ import annotations

from dataclasses import dataclass
import re

from taskdive.agents.app_controls import ControlRequest, parse_control
from taskdive.agents.app_launcher import (
    catalog_app_aliases,
    catalog_hosts,
    is_safe_app_launch_target,
)
from taskdive.agents.camera import CameraPhoto, photo_requested
from taskdive.agents.appearance import color_mode_request
from taskdive.agents.desktop_language import (
    ENDING,
    DesktopError,
    NON_REQUEST,
    POLITE,
    QUESTION,
    RejectedCommand,
    UNSAFE,
    correct_command_typos,
)
from taskdive.agents.desktop_plan import (
    APPS,
    Action,
    _CREATIVE_WRITE_RE,
    _REPEAT_TEXT_RE,
    compile_command,
    parse_direct_desktop_action,
)
from taskdive.agents.gmail import parse_gmail
from taskdive.agents.documents import document_request
from taskdive.agents.goals import SENSITIVE, goals
from taskdive.agents.media_controls import parse_media
from taskdive.agents.paint import parse_drawing
from taskdive.agents.sample_text import sample_request
from taskdive.agents.shortcuts import ShortcutSequence, parse_shortcut
from taskdive.agents.timers import timer_request
from taskdive.agents.whatsapp import parse_whatsapp
from taskdive.agents.whatsapp_actions import parse_whatsapp_action


@dataclass(frozen=True, repr=False)
class InAppTask:
    app: str
    task: str
    hwnd: int | None = None


@dataclass(frozen=True, repr=False)
class ControlSequence:
    controls: tuple[ControlRequest, ...]


@dataclass(frozen=True, repr=False)
class BackgroundRequest:
    control: ControlRequest


@dataclass(frozen=True, repr=False)
class NotepadWriteRequest:
    prompt: str
    new_document: bool = False


@dataclass(frozen=True)
class NewNote:
    """Open a unique text file for a workflow that explicitly requests saving."""


@dataclass(frozen=True)
class SaveNote:
    """Save only the verified output of this run."""


@dataclass(frozen=True, repr=False)
class SendNote:
    recipient: str
    web: bool = False


@dataclass(frozen=True, repr=False)
class ClearNotepadRequest:
    use_foreground: bool = False


_NOTEPAD_NAME = r"(?:(?:a |an |the |this |my )?(?:(?:new|fresh|blank) )?(?:note ?pad|np|notepd|text editor)(?: (?:file|tab|window|document|note|page))?)"
_NOTEPAD_NAME_CAP = r"(?:(?:a |an |the |this |my )?(?:(?P<is_new>new|fresh|blank) )?(?:note ?pad|np|notepd|text editor)(?: (?:file|tab|window|document|note|page))?)"
_NOTEPAD_GEN_LEAD = re.compile(
    rf"^(?:(?:open|launch|start|create|make|pull up|bring up|use|switch to|go to|in|into|inside|on) )?{_NOTEPAD_NAME_CAP}"
    rf"(?:,? (?:and then|then|and|to) |[:, ]+)(?P<task>.+)$",
    re.I,
)
_NOTEPAD_GEN_TRAIL = re.compile(
    rf"^(?P<task>.+?)\s+(?:in|into|inside|on|using)\s+{_NOTEPAD_NAME_CAP}$",
    re.I,
)
_NOTEPAD_GEN_START = re.compile(
    r"^(?:(?:write|write down|type|type out|insert|enter|put|jot down|note down|add|draft|compose|create|generate|make|"
    r"explain|describe|summarize|give me|tell me|list|answer|solve|say)\b|"
    r"(?:what is|who is|why is|how to|how does)\b)",
    re.I,
)
_NOTEPAD_CLEAR_RE = re.compile(
    rf"^(?:"
    rf"(?:(?:open|launch|start|switch to|go to|in|on|inside)\s+)?{_NOTEPAD_NAME}[, ]+(?:and\s+)?"
    rf"(?:clear|erase|empty|wipe|clean|clear all|delete all|remove all)"
    rf"(?:\s+(?:the|all|existing|current|this))?"
    rf"(?:\s+(?:content|contents|text|words|lines|page|document|tab|everything|it|screen))*"
    rf"|"
    rf"(?:clear|erase|empty|wipe|clean|clear all|delete all|remove all)"
    rf"(?:\s+(?:the|all|existing|current|this))?"
    rf"(?:\s+(?:content|contents|text|words|lines|page|document|tab|everything|it|screen))*"
    rf"\s+(?:in|inside|on|from|of)\s+{_NOTEPAD_NAME}"
    rf"|"
    rf"(?:clear|erase|empty|wipe|clean)\s+{_NOTEPAD_NAME}"
    rf")$",
    re.I,
)
_NOTEPAD_DETERMINISTIC_RE = re.compile(
    r"^(?:select all|copy|undo|redo|new tab|next tab|previous tab|"
    r"maximize|minimize|restore|snap left|snap right|scroll up|scroll down|"
    r"(?:click|press|open|close|switch)\b.*)$",
    re.I,
)


def parse_notepad_clear(
    command: str, *, foreground: int | None = None
) -> list[ClearNotepadRequest] | None:
    """Clear text inside a running or focused Notepad window without file operations."""
    if not command or len(command) > 800 or not command.isprintable():
        return None
    text = correct_command_typos(
        POLITE.sub("", command.strip()).strip(" .!?").replace("’", "'")
    )
    if not text or re.search(
        r"\b(?:no|not|never|don'?t|can'?t|won'?t|unless|without|file|folder)\b",
        text,
        re.I,
    ):
        return None
    if _NOTEPAD_CLEAR_RE.fullmatch(text):
        return [ClearNotepadRequest(use_foreground=False)]
    if foreground and re.fullmatch(
        r"(?:(?:in|on)\s+(?:this|the current)\s+(?:app|window)[, ]+)?"
        r"(?:clear|erase|empty|wipe|clean)"
        r"(?:\s+(?:the|all|existing|current|this))?"
        r"\s+(?:content|contents|text|words|lines|page|document|everything|screen)",
        text,
        re.I,
    ):
        return [ClearNotepadRequest(use_foreground=True)]
    return None


def parse_notepad_generate(command: str, enclave) -> list[Action | NotepadWriteRequest] | None:
    """Use local sample prose for bare counts and Qwen for open-ended writing."""
    if not command or len(command) > 800 or not command.isprintable():
        return None
    text = correct_command_typos(
        POLITE.sub("", command.strip()).strip(" .!?").replace("’", "'")
    )
    if (
        not text
        or re.search(
            r"\b(?:no|not|never|don'?t|can'?t|won'?t|shouldn'?t|wouldn'?t|isn'?t|"
            r"cancel|stop|avoid|unless|without|instead|whether|suppose|imagine|"
            r"tell me how|show me how|explain how)\b",
            text,
            re.I,
        )
        or re.match(r"^(?:can|could|may|should) i\b", command.strip(), re.I)
        or re.match(r"^(?:how do i|what happens if)\b", text, re.I)
    ):
        return None
    lead_match = _NOTEPAD_GEN_LEAD.fullmatch(text)
    trail_match = _NOTEPAD_GEN_TRAIL.fullmatch(text)
    match = lead_match or trail_match
    if not match:
        return None
    task = match.group("task").strip()
    new_doc = bool(match.group("is_new"))
    # Explicit quotes stay strictly literal.
    if re.search(
        r"""^(?:(?:type|write|insert|enter|jot down|note down)\b\s*:?\s*)?["“']""",
        task,
        re.I,
    ):
        return None
    # Repetition and clear/edit commands stay deterministic.
    stripped_body = re.sub(
        r"^(?:type(?: out)?|write(?: down)?|insert|enter|jot down|note down)\s*:?\s+",
        "",
        task,
        flags=re.I,
    ).strip()
    if stripped_body != task and (sample := sample_request(stripped_body)):
        return [
            Action(action="open", value="notepad"),
            Action(action="type", value=enclave.vault.tokenize("TEXT", sample)),
        ]
    # A topic after "about" asks for prose, even without a genre or word count.
    topic = re.fullmatch(
        r"(?:say|tell(?: me)?|write|type)(?: something| a few words)? about (.+)",
        task,
        re.I,
    )
    if topic:
        task = "write a short paragraph about " + topic[1]
    if _REPEAT_TEXT_RE.fullmatch(stripped_body) or _NOTEPAD_DETERMINISTIC_RE.fullmatch(
        task
    ):
        return None
    has_start_verb = bool(_NOTEPAD_GEN_START.search(task))
    is_generative = (
        bool(_CREATIVE_WRITE_RE.search(task))
        or bool(
            re.match(
                r"^(?:explain|describe|summarize|draft|compose|generate|"
                r"give me|tell me|list|answer|solve|what is|who is|why is|how to|how does)\b",
                task,
                re.I,
            )
        )
        or bool(re.match(r"^(?:write|make|create)\s+(?:a|an|some|\d+)\b", task, re.I))
        or (
            bool(trail_match)
            and not re.match(
                r"^(?:type|write|insert|enter|jot down|note down)\b", task, re.I
            )
            and len(task.split()) >= 2
        )
    )
    if (lead_match and not has_start_verb) or not is_generative:
        return None
    prompt = re.sub(r"^(?:type(?: out)?|insert|enter)\s+", "", task, flags=re.I).strip()
    if re.fullmatch(r"(?:about\s+(?:your ?self|ur ?self)(?:\s+.*)?)", prompt, re.I):
        prompt = "write " + prompt
    return [Action(action="open", value="notepad"), NotepadWriteRequest(prompt, new_doc)]


_NOTE_JOIN = r"(?:\s*[,;.]\s*|\s+)(?:and then |and after that |after that |afterwards |next |then |and |& |n )?"
_NOTE_ITEM = r"(?:it|that|this|(?:the |that |this )?(?:saved )?(?:file|document|doc|note|content|text|matter))"
_WA_APP = r"(?:whats\s?app|wapp|wa|wp)"
_WA_TAIL = rf"(?:on|via|through|thru|using|in|over|by)\s+(?:the\s+)?{_WA_APP}(?P<web>\s+web)?(?:\s+(?:app|desktop))?"
_SAVE_NOTE = re.compile(
    rf"(?P<writing>.+?)(?P<join>{_NOTE_JOIN})save"
    rf"(?: as(?: a)?(?: file| text file| txt| note)?)?"
    rf"(?: {_NOTE_ITEM})?"
    rf"(?:\s+(?:as(?: a)?(?: file| text file| txt| note)?|in notepad|locally))?"
    rf"(?P<rest>\b.*)",
    re.I,
)
_SEND_JOIN = r"(?:[,;.]\s*)?(?:(?:and then|and after that|after that|afterwards|next|then|and|&|n)\s+)?"
_SEND_TO_FIRST = re.compile(
    rf"{_SEND_JOIN}(?:send|share|forward|deliver|pass|attach(?:\s+and\s+send)?)"
    rf"(?:\s+{_NOTE_ITEM})?\s+(?:to|with)\s+(?P<name>.+?)(?:\s+{_WA_TAIL})?",
    re.I,
)
_SEND_APP_FIRST = re.compile(
    rf"{_SEND_JOIN}(?:send|share|forward|deliver|pass|attach(?:\s+and\s+send)?)"
    rf"(?:\s+{_NOTE_ITEM})?\s+{_WA_TAIL}\s+to\s+(?P<name>.+?)",
    re.I,
)
_SEND_WHATSAPP_VERB = re.compile(
    rf"{_SEND_JOIN}{_WA_APP}(?P<web>\s+web)?(?:\s+{_NOTE_ITEM})?(?:\s+to)?\s+(?P<name>.+?)",
    re.I,
)
_BAD_RECIPIENT_WORDS = re.compile(
    r"\b(?:and|or|then|to|on|via|through|thru|using|in|over|by|everyone|them|him|her|me|someone|anyone|"
    r"person|someone|group|send|share|forward|email|gmail|outlook|telegram|discord|slack|teams|whatsapp|wa|wp|delete)\b",
    re.I,
)


def _clean_unquoted_note_text(writing: str) -> str | None:
    """Extract clean literal note text if the user omitted quotation marks in a note chain."""
    m = _NOTEPAD_GEN_LEAD.fullmatch(writing) or _NOTEPAD_GEN_TRAIL.fullmatch(writing)
    if not m:
        return None
    body = m.group("task").strip()
    body = re.sub(
        r"^(?:type(?: out)?|write(?: down)?|insert|enter|put|jot down|note down|add|say)\b\s*:?\s*",
        "",
        body,
        flags=re.I,
    ).strip()
    if (
        not body
        or len(body) > 512
        or '"' in body
        or NON_REQUEST.search(body)
        or QUESTION.search(body)
        or UNSAFE.search(body)
        or re.search(r"\b(?:if|send|share|email|delete|whatsapp|file|save)\b", body, re.I)
    ):
        return None
    return body


def _parse_send_note(rest: str) -> SendNote:
    send = (
        _SEND_APP_FIRST.fullmatch(rest)
        or _SEND_WHATSAPP_VERB.fullmatch(rest)
        or _SEND_TO_FIRST.fullmatch(rest)
    )
    if not send:
        raise RejectedCommand("Specify one saved WhatsApp contact by full name.")
    raw_name = send["name"].strip()
    cleaned_name = ENDING.sub("", raw_name).strip(" ,.!?")
    cleaned_name = re.sub(
        rf"\s+{_WA_TAIL}$", "", cleaned_name, flags=re.I
    ).strip(" ,.!?")
    web = bool(send.groupdict().get("web")) or bool(
        re.search(rf"\b{_WA_APP}\s+web\b", rest, re.I)
    )
    if (
        not cleaned_name
        or not re.fullmatch(r"[\w .'’\-]{2,80}", cleaned_name)
        or _BAD_RECIPIENT_WORDS.search(cleaned_name)
        or not any(c.isalpha() for c in cleaned_name)
    ):
        raise RejectedCommand("Specify one saved WhatsApp contact by full name.")
    return SendNote(cleaned_name, web)


def _note_workflow(command, enclave):
    """Plan the entire chain from operator input before generating any content."""
    text = ENDING.sub(
        "",
        correct_command_typos(
            POLITE.sub("", command.strip()).strip(" .!?").replace("’", "'")
        ),
    ).strip(" .!?")
    if not re.search(r"\bsave\b", text, re.I) or not re.search(
        r"\b(?:note ?pad|np|notepd|text editor)\b", text, re.I
    ):
        return None
    if len(command) > 800 or not command.isprintable():
        raise RejectedCommand("Use a single short Notepad request.")
    # Mask quotes before splitting so a literal can itself contain "save and send".
    masked = re.sub(
        r""""[^"]*"|“[^”]*”|(?<!\w)'[^']*'(?!\w)""", lambda m: "_" * len(m[0]), text
    )
    match = _SAVE_NOTE.fullmatch(masked)
    if not match:
        return None
    writing = text[: match.end("writing")].strip()
    if not match["join"].strip() and not _NOTEPAD_GEN_TRAIL.fullmatch(writing):
        # "Write about how to save water" is a topic, not a save command.
        return None
    if re.search(r'["“”]|\b(?:if|send|share|email|delete)\b', match["writing"], re.I):
        raise RejectedCommand("Use a direct Notepad request before saving.")
    steps = parse_notepad_generate(writing, enclave)
    if not steps:
        quoted = re.fullmatch(
            rf'(?:(?:open|launch|start|use|switch to|in|into|on) )?{_NOTEPAD_NAME}{_NOTE_JOIN}(?:type|write|insert|enter|put) (?:"[^"]+"|“[^”]+”|'
            r"'[^']+')",
            writing,
            re.I,
        ) or re.fullmatch(
            rf'(?:type|write|insert|enter|put) (?:"[^"]+"|“[^”]+”|\'[^\']+\') (?:in|into|inside|on) {_NOTEPAD_NAME}',
            writing,
            re.I,
        )
        if quoted:
            try:
                steps = compile_command(writing, None, enclave).steps
            except DesktopError as exc:
                raise RejectedCommand("Couldn’t verify the text to save.") from exc
            if [s.action for s in steps] != ["open", "type"] or steps[0].value != "notepad":
                raise RejectedCommand("Only a new Notepad note can be saved this way.")
        elif literal_body := _clean_unquoted_note_text(writing):
            token = enclave.vault.tokenize("TEXT", literal_body)
            steps = [Action(action="open", value="notepad"), Action(action="type", value=token)]
        else:
            raise RejectedCommand(
                "Write about a topic or quote the text to save in Notepad."
            )
    steps = [NewNote(), steps[1], SaveNote()]
    rest = text[match.start("rest") :].strip()
    if rest:
        steps.append(_parse_send_note(rest))
    return steps


@dataclass(frozen=True, repr=False)
class ViewCommand:
    operation: str
    hwnd: int


_VIEW = {
    "zoom in": "ctrl+=", "zoom out": "ctrl+-", "reset zoom": "ctrl+0",
    "page up": "pageup", "page down": "pagedown", "next tab": "ctrl+tab",
    "previous tab": "ctrl+shift+tab", "close tab": "ctrl+w",
    "close this tab": "ctrl+w", "close current tab": "ctrl+w",
}


_LAUNCH = r"(?:open|launch|start|pull up|bring up|go to|use|load|run)"
_VERB = (
    r"(?:draw|sketch|create|make|play|watch|pause|search|find|look up|click|tap|press|"
    r"select|choose|pick|expand|collapse|toggle|enable|disable|turn on|turn off|"
    r"show|go to|navigate to|switch to|change|adjust|view|fill|set|type|write|enter|calculate|perform|scroll)"
)
_JOIN = r"(?:,? (?:and then|and|then|to|&|n) |[,;] *|: +)"
_SEPARATE = re.compile(
    rf'(?:,? (?:and then|then) |; *| and (?={_VERB}\b|open ))(?=(?:[^"]*"[^"]*")*[^"]*$)',
    re.I,
)


def followup(command: str) -> InAppTask | None:
    text = POLITE.sub("", command.strip())
    if QUESTION.search(text) or not command.isprintable() or len(command) > 800:
        return None
    match = re.fullmatch(rf"{_LAUNCH} (.+?){_JOIN}(.+)", text, re.I) or re.fullmatch(
        rf"(?:{_LAUNCH} |in |on )?(.+?)[, ]+({_VERB}\b .+)", text, re.I
    )
    if not match:
        return None
    app, task = match.groups()
    app = app.strip()
    if app.casefold() not in {"the current app", "the current window"}:
        app = re.sub(r"^(?:the |my )", "", app, flags=re.I)
    base = re.sub(r" (?:app|application)$", "", app, flags=re.I)
    if base != app and (
        base.casefold() in APPS or base.casefold() in catalog_app_aliases()
    ):
        app = base
    if "." in app and not app.lower().endswith(".exe"):
        host = (
            app.casefold()
            .removeprefix("https://")
            .removesuffix("/")
            .removeprefix("www.")
        )
        if host not in catalog_hosts():
            raise RejectedCommand(
                "Use a supported website name or focus the site and say ‘in this app’."
            )
        app = host
    if (
        not is_safe_app_launch_target(app)
        or NON_REQUEST.search(app)
        or re.search(
            r"\b(?:and|then|open|launch|start|type|write|enter|search|click|send)\b",
            app,
            re.I,
        )
    ):
        return None
    if re.match(r"^(?:can|could|may|should) i\b", command.strip(), re.I):
        raise RejectedCommand("Use a direct desktop command.")
    return InAppTask(app, POLITE.sub("", task.strip()))


def _controls(request, foreground):
    # A named new item is a verified two-step form, not a generic launch.
    # Require an exact New <item> control and an empty Title or Name field.
    form = re.fullmatch(
        r'(?:create|make|add) (?:a |an )?(?:new )?([\w -]{1,40}) (titled|named|called) "([^"]{1,512})"',
        request.task,
        re.I,
    )
    if form:
        if any(regex.search(form[1]) for regex in (SENSITIVE, UNSAFE, NON_REQUEST)):
            raise RejectedCommand("Choose a non-sensitive item to draft.")
        field = "Title" if form[2].casefold() == "titled" else "Name"
        steps = (
            parse_control(
                f"In {request.app}, click New {form[1]}", foreground=foreground
            ),
            parse_control(
                f'In {request.app}, fill {field} with "{form[3]}"',
                foreground=foreground,
            ),
        )
        if not all(steps):
            raise RejectedCommand("Name the New control and the field to fill.")
        return ControlSequence(steps)
    parts = _SEPARATE.split(request.task)
    if len(parts) > 8:
        raise RejectedCommand("Use up to eight controls at a time.")
    controls = []
    for part in parts:
        if (
            controls
            and controls[-1].operation == "search"
            and re.fullmatch(
                r"(?:open|click|click on) (?:it|that|the result|the matching result)[.!?]?",
                part,
                re.I,
            )
        ):
            search = controls[-1]
            controls.append(
                ControlRequest(search.app, "open_result", search.value, hwnd=search.hwnd)
            )
            continue
        part = re.sub(
            r"^(?:show|view|navigate to|go to|open) (?:the )?",
            "open the ",
            part,
            flags=re.I,
        )
        part = re.sub(r"^click on ", "click ", part, flags=re.I)
        part = re.sub(r"^(?:search|find) (?:for )?", "search for ", part, flags=re.I)
        control = parse_control(f"In {request.app}, {part}", foreground=foreground)
        if not control or control.app != request.app:
            return None
        controls.append(control)
    return controls[0] if len(controls) == 1 else ControlSequence(tuple(controls))


def desktop_steps(command, enclave, *, foreground=None):
    """Plan the whole request before dispatch. Preserve literal text and specialist paths."""
    text = POLITE.sub("", command.strip())
    if re.match(r"^(?:can|could|may|should) i\b", command.strip(), re.I):
        raise RejectedCommand("Use a direct desktop command.")
    # Normalize conversational verbs only at the start of a direct request.
    # Never rewrite these words inside a message or quoted text.
    if re.match(r"^would (?:you|u) mind ", command.strip(), re.I):
        text = re.sub(r"^(?:opening|launching|starting) ", "open ", text, flags=re.I)
        text = re.sub(r"^(?:typing|writing) ", "type ", text, flags=re.I)
        command = re.sub(
            r"^(open [\w ]+? (?:and then|and|then) )(?:typing|writing) ",
            r"\1type ", text, flags=re.I,
        )
    operation = text.casefold().rstrip(" .!?")
    if photo_requested(ENDING.sub("", operation)):
        return [CameraPhoto()]
    if draft := document_request(command):
        return [draft]
    if blank := re.fullmatch(
        r"(?:create|make|build) (?:an? )?(?:(excel|powerpoint) )?(spreadsheet|workbook|presentation|deck)(?: in (excel|powerpoint))?",
        operation,
    ):
        app = "excel" if blank[2] in {"spreadsheet", "workbook"} else "powerpoint"
        if (blank[1] or blank[3]) == app and not (blank[1] and blank[3]):
            return compile_command(f"Open {app} and create a new {blank[2]}", None, enclave).steps
    if timer := timer_request(ENDING.sub("", operation)):
        return [timer]
    if mode := color_mode_request(ENDING.sub("", operation)):
        return [mode]
    if foreground and operation in _VIEW:
        return [ViewCommand(operation, foreground)]
    background = re.fullmatch(r"in the background[, ]+(.+)", text, re.I)
    if background:
        control = parse_control(background[1])
        if not control or control.operation not in {
            "select", "choose", "pick", "toggle", "enable", "disable", "turn on",
            "turn off", "switch on", "switch off", "expand", "collapse", "fill",
        }:
            raise RejectedCommand("Name an open app and a switch, selection or empty field.")
        return [BackgroundRequest(control)]
    workflow = _note_workflow(command, enclave)
    if workflow:
        return workflow
    direct = (
        parse_gmail(command)
        or parse_whatsapp(command)
        or parse_whatsapp_action(command)
        or parse_drawing(command)
    )
    if direct:
        return [direct]
    clear_steps = parse_notepad_clear(command, foreground=foreground)
    if clear_steps:
        return clear_steps
    gen_steps = parse_notepad_generate(command, enclave)
    if gen_steps:
        return gen_steps
    shortcut = parse_shortcut(command, foreground=foreground)
    if shortcut:
        if isinstance(shortcut, ShortcutSequence):
            return list(shortcut.steps)
        return [shortcut]
    # A panel prefix or a control named "Show grid" can look like an app
    # followed by a verb. Resolve explicit panel scopes before splitting.
    if re.search(
        r"\b(?:panel|pane|section|sidebar|toolbar|group|dialog|ribbon)\b", command, re.I
    ) and (
        len(_SEPARATE.split(command)) == 1
        or re.search(r"\btab,? (?:and then|then|and) ", command, re.I)
    ):
        scoped = parse_control(command, foreground=foreground)
        if scoped and scoped.panel:
            return [scoped]
    req = followup(command)
    if not req and (scope := re.fullmatch(
        r"((?:change|adjust|set) .+? to .+?) (?:in|inside) ([\w -]+)", text, re.I
    )):
        req = followup(f"Open {scope[2]} and {scope[1]}")
    if not req:
        text = re.sub(r"^click on ", "click ", text, flags=re.I)
        direct = (
            parse_media(command, foreground=foreground)
            or parse_control(text, foreground=foreground)
            or parse_direct_desktop_action(command)
        )
        if not direct and foreground:
            if re.match(
                r"^(?:click|tap|toggle|enable|disable|expand|collapse) ", text, re.I
            ) and not re.search(r"\b(?:in|inside|on) \w", text, re.I):
                direct = parse_control(f"In this app, {text}", foreground=foreground)
            elif re.match(
                r"^(?:play|watch|start playing|resume|pause|skip|next|previous|mute|unmute)\b",
                text,
                re.I,
            ) and not re.search(r"\b(?:in|inside|on|using|with|via) \w", text, re.I):
                direct = parse_media(f"In this app, {text}", foreground=foreground)
        return [direct] if direct else compile_command(command, None, enclave).steps

    if req.app.casefold() in {"windows clock", "windows settings"}:
        req = InAppTask(req.app.split()[1], req.task)
    normalized = f"Open {req.app} and {req.task}"
    match = re.fullmatch(r"(?:open|switch to) (.+)", req.task, re.I)
    if match and any(match[1].lower() in names for names in APPS.values()):
        return compile_command(normalized, None, enclave).steps
    direct = parse_media(normalized, foreground=foreground)
    if direct:
        return [direct]
    # Keep quoted Notepad content opaque, even when it contains command words.
    target = re.sub(r"^(?:a )?(?:new|fresh|blank) ", "", req.app.casefold())
    if target in APPS["notepad"] and re.match(
        r"^(?:type|write|enter|insert|jot down|note down)\b", req.task, re.I
    ):
        return compile_command(f"Open Notepad and {req.task}", None, enclave).steps
    if re.search(
        r"\b(?:new|fresh|blank|empty)\s+(?:one|tab|tabs|workbook|workbooks|spreadsheet|spreadsheets|sheet|sheets|document|documents|doc|docs|docx|presentation|presentations|ppt|ppts|pptx|deck|decks|slide|slides)\b",
        req.task,
        re.I,
    ):
        try:
            return compile_command(normalized, None, enclave).steps
        except DesktopError:
            pass
    controls = _controls(req, foreground)
    if controls:
        return [controls]
    # Resolve state changes and mixed navigation before the short command
    # planner can reduce the request to a launch or a partial shortcut.
    if re.search(r"(?:^|(?:then|and|;) )(?:(?:change|set|adjust|switch) .+? to |turn .+? (?:on|off)\b|make .+ (?:dark|light|compact)$)", req.task, re.I):
        goals(req.task)
        if req.app.casefold() in {"this app", "this window", "the current app", "the current window"}:
            if not foreground:
                raise RejectedCommand("Focus the application before opening TaskDive.")
            return [InAppTask(req.app, req.task, foreground)]
        return [req]
    if re.match(r"^(?:draw|sketch|paint)\b", req.task, re.I):
        raise RejectedCommand(
            "Try drawing one circle, oval, rectangle, square, triangle or line in Paint."
        )
    try:
        steps = compile_command(normalized, None, enclave).steps
    except RejectedCommand:
        raise
    except DesktopError:
        steps = []
    if len(steps) > 1 or (steps and steps[0].action not in {"open", "switch"}):
        return steps
    if (
        NON_REQUEST.search(req.task)
        or QUESTION.search(req.task)
        or UNSAFE.search(req.task)
        or re.match(
            r"^(?:type|write|enter|insert|calculate|perform|click|fill|set)\b",
            req.task,
            re.I,
        )
    ):
        raise RejectedCommand("Couldn’t verify every action. Name one visible control.")
    if len(_SEPARATE.split(req.task)) > 1:
        goals(req.task)
    if req.app.casefold() in {"this app", "this window", "the current app", "the current window"}:
        if not foreground:
            raise RejectedCommand("Focus the application before opening TaskDive.")
        return [InAppTask(req.app, req.task, foreground)]
    return [req]
