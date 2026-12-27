"""Translate conversational phrases into explicit requests for the local planner."""

from __future__ import annotations

from decimal import Decimal
import re

from rapidfuzz import fuzz
from rapidfuzz.distance import DamerauLevenshtein

from taskdive.agents.intent_model import load_intents


_TYPO_MAP = {
    "clsoe": "close",
    "clse": "close",
    "clos": "close",
    "cls": "close",
    "opne": "open",
    "oepn": "open",
    "opn": "open",
    "swicth": "switch",
    "swtich": "switch",
    "swich": "switch",
    "tyep": "type",
    "tpye": "type",
    "wrtie": "write",
    "wirte": "write",
    "maxmize": "maximize",
    "maximze": "maximize",
    "minmize": "minimize",
    "minimze": "minimize",
    "selct": "select",
    "scrol": "scroll",
    "scrll": "scroll",
    "caluclate": "calculate",
    "calculat": "calculate",
    "claer": "clear",
    "clera": "clear",
    "eraze": "erase",
    "notpad": "notepad",
    "notepda": "notepad",
    "noteapd": "notepad",
    "noteoad": "notepad",
    "whatsap": "whatsapp",
    "whatspp": "whatsapp",
    "whtsapp": "whatsapp",
    "whastapp": "whatsapp",
    "whatapp": "whatsapp",
    "watsapp": "whatsapp",
    "whstapp": "whatsapp",
    "whtsap": "whatsapp",
    "whatsaap": "whatsapp",
    "calcualtor": "calculator",
    "calclator": "calculator",
    "calulator": "calculator",
    "caluclator": "calculator",
    "calculater": "calculator",
    "calculatr": "calculator",
    "chorme": "chrome",
    "chrmoe": "chrome",
    "chrom": "chrome",
    "powerpint": "powerpoint",
    "powepoint": "powerpoint",
    "powerpoit": "powerpoint",
    "powerpont": "powerpoint",
    "exel": "excel",
    "excell": "excel",
    "excle": "excel",
    "saev": "save",
    "svae": "save",
    "snd": "send",
    "sned": "send",
    "sedn": "send",
    "snde": "send",
    "sahre": "share",
    "paest": "paste",
    "patse": "paste",
    "cpoy": "copy",
    "coyp": "copy",
    "refesh": "refresh",
    "refrsh": "refresh",
    "explian": "explain",
    "explin": "explain",
    "sumarize": "summarize",
    "summarze": "summarize",
    "sumary": "summary",
    "summry": "summary",
    "genrate": "generate",
    "generte": "generate",
    "cretae": "create",
    "thru": "through",
    "throuhg": "through",
    "throuh": "through",
    "trough": "through",
    "abotu": "about",
    "contnt": "content",
    "contxt": "context",
    "cntxt": "context",
    "cntent": "content",
    "messge": "message",
    "messege": "message",
    "mesage": "message",
    "documet": "document",
    "documnet": "document",
    "docment": "document",
    "evrything": "everything",
    "everythng": "everything",
    "somethng": "something",
    "somthing": "something",
    "anythng": "anything",
    "anyting": "anything",
    "smth": "something",
    "smthg": "something",
    "shrtcut": "shortcut",
    "shortct": "shortcut",
    "shorcut": "shortcut",
    "widow": "window",
    "windw": "window",
    "wndow": "window",
}


def correct_command_typos(text: str) -> str:
    """Fix common keyboard transpositions outside opaque tokens or quotes."""
    parts = re.split(r'(\[TEXT_\d+\]|"[^"]*"|\'[^\']*\'|“[^”]*”)', text)
    for idx in range(0, len(parts), 2):
        parts[idx] = re.sub(
            r"\b[a-z]+\b",
            lambda m: _TYPO_MAP.get(m.group(0).lower(), m.group(0)),
            parts[idx],
            flags=re.I,
        )
    return "".join(parts)


class DesktopError(Exception):
    """An operator-facing status with no command or captured content."""


class RejectedCommand(DesktopError):
    """A non-request or ambiguous target must not be retried by another controller."""


AMBIGUOUS = "I’m unsure what to do. Try one action and name the app."
POLITE = re.compile(
    r"^(?:(?:yo|hey|hi|bruh|bro|dude|fam|bestie|ayy|sup|umm|uh|okay|ok|lowkey|fr|tbh|ngl|literally|"
    r"taskdive|spotlight|pls+|plz|please|kindly|just|gimme|lemme|go ahead and|go on and|help me(?: to)?|assist me(?: to)?|"
    r"do me a favor(?: and)?|would (?:you|u) mind|(?:can|could|would|will) (?:you|u|we)(?: (?:please|pls+|plz))?|"
    r"i(?:['’]d like| would like| want| need)(?: (?:you|u))? to|let's|can i|could i)[:, ]+)+",
    re.I,
)
ENDING = re.compile(
    r"(?:[, ]+(?:please|pls+|plz|thank you|thank u|thanks a lot|thanks|tyvm|ty|thx|for me|for us|"
    r"real quick|for now|right away|right now|right nw|rn|now|immediately|quickly|quick|super fast|fast|"
    r"asap|already|on my pc|on my laptop|on windows|buddy|mate|fr|ngl|tbh|lowkey|bro|dude|fam|bestie))+$",
    re.I,
)
NON_REQUEST = re.compile(
    r"\b(?:no|not|never|don'?t|can'?t|won'?t|shouldn'?t|wouldn'?t|isn'?t|"
    r"cancel|stop|avoid|unless|without|instead|if|whether|suppose|imagine|or|"
    r"explain|tell me how|show me how)\b",
    re.I,
)
UNSAFE = re.compile(
    r"\b(?:delete|remove|submit|send|purchase|pay|"
    r"install|uninstall|execute|format disk|shut ?down|save|upload|download|"
    r"paste|email|post|share|restart|powershell|cmd)\b",
    re.I,
)
QUESTION = re.compile(
    r"^(?:how (?!much is )|what (?:does|did|would|happens)|when |why |where |"
    r"who |is |are |did |does |should |would |will |i (?:opened|was|have|had) )",
    re.I,
)
# The classifier may suggest an action, but it cannot supply a target or literal.
CUES = {
    "close": r"close|quit|exit|shut",
    "open": r"open|opn|oepn|launch|run|start|strt|fire|boot|pull|pop|bring|get|show|load|need|want|wanna|like|give|gimme|use|turn on|hop|head|hit",
    "switch": r"switch|back|focus|jump|bring|return|go|take|foreground|front|move",
    "select_all": r"all|everything|whole|entire|every",
    "copy": r"copy|clipboard",
    "undo": r"undo|reverse|revert|take back|take that back|roll back|back one edit",
    "redo": r"redo|undid|undone|undo|bring back|restore the edit",
    "maximize": r"maximi[sz]e|bigger|larger|enlarge|expand|full ?screen|fill|whole screen|entire screen|max out",
    "minimize": r"minimi[sz]e|hide|tuck|away|taskbar|collapse|out of the way",
    "restore": r"restore|unmaximi[sz]e|normal|original size|old size|previous size|windowed|exit|leave|back the way",
    "snap_left": r"left",
    "snap_right": r"right",
    "new_tab": r"new|fresh|blank|empty|another|add|create|make|one more",
    "next_tab": r"next|forward|right|following",
    "previous_tab": r"previous|prior|back|left|last|backwards",
    "scroll_up": r"up|upwards?|higher",
    "scroll_down": r"down|downwards?|lower",
    "click": r"click|press|choose|hit|pick|open|show|select|go to",
    "type": r"type|write|insert|enter|put|jot|note down",
}

SMALL = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
NUMBERS = {name: i for i, name in enumerate(SMALL)}
TENS = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
NUMBERS.update({name: i * 10 for i, name in enumerate(TENS, 2)})
NUMBER_WORD = re.compile(r"\b(?:" + "|".join(NUMBERS) + r")\b")
NUM = r"(\d+(?:\.\d+)?)"
_CALC_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?|[+\-*/()]|.")
_CALC_NUM_RE = re.compile(r"\d{1,12}(?:\.\d{1,10})?")


def normalize_arithmetic_text(text: str, *, allow_brackets: bool = True) -> str:
    """Normalize arithmetic operators, BODMAS 'of', 'x', and implicit multiplication."""
    lowered = text.lower().translate(str.maketrans("×÷−", "*/-"))
    if allow_brackets and "[text_" not in lowered:
        lowered = re.sub(
            r"\[(?=[\d\s+\-*/().x×÷−]*\])",
            "(",
            lowered,
        )
        lowered = re.sub(r"\{(?=[\d\s+\-*/().x×÷−]*\})", "(", lowered)
        lowered = lowered.replace("]", ")").replace("}", ")")
    for words, op in (
        ("plus", "+"),
        ("minus", "-"),
        ("times|multiplied by", "*"),
        ("divided by|over", "/"),
    ):
        lowered = re.sub(rf"\b(?:{words})\b", op, lowered)
    lowered = re.sub(r"(?<=[\d)])\s*\bof\b\s*(?=[\d(])", "*", lowered)
    lowered = re.sub(r"(?<=[\d)])\s*x\s*(?=[\d(+-])", "*", lowered)
    lowered = re.sub(r"(?<=\d)\s*(?=\()", "*", lowered)
    lowered = re.sub(r"(?<=\))\s*(?=[\d(])", "*", lowered)
    return re.sub(r"\s+", "", lowered)


def evaluate_arithmetic(
    expression: str, *, allow_zero_division: bool = False
) -> Decimal:
    """Parse and evaluate a BODMAS arithmetic expression safely with Decimal."""
    if (
        not expression
        or len(expression) > 128
        or not re.fullmatch(r"[0-9+\-*/().]+", expression)
    ):
        raise ValueError("Invalid arithmetic expression.")
    tokens = _CALC_TOKEN_RE.findall(expression)
    if "".join(tokens) != expression:
        raise ValueError("Invalid arithmetic token.")
    pos = 0
    binary_ops = 0

    def parse_expr() -> Decimal:
        nonlocal pos, binary_ops
        value = parse_term()
        while pos < len(tokens) and tokens[pos] in ("+", "-"):
            op = tokens[pos]
            pos += 1
            binary_ops += 1
            rhs = parse_term()
            value = value + rhs if op == "+" else value - rhs
        return value

    def parse_term() -> Decimal:
        nonlocal pos, binary_ops
        value = parse_factor()
        while pos < len(tokens) and tokens[pos] in ("*", "/"):
            op = tokens[pos]
            pos += 1
            binary_ops += 1
            rhs = parse_factor()
            if op == "*":
                value *= rhs
            elif rhs == 0:
                if not allow_zero_division:
                    raise ZeroDivisionError("Division by zero is undefined.")
                value = Decimal(0)
            else:
                value /= rhs
        return value

    def parse_factor() -> Decimal:
        nonlocal pos
        if pos < len(tokens) and tokens[pos] in ("+", "-"):
            sign = tokens[pos]
            pos += 1
            val = parse_factor()
            return -val if sign == "-" else val
        return parse_primary()

    def parse_primary() -> Decimal:
        nonlocal pos
        if pos >= len(tokens):
            raise ValueError("Unexpected end of arithmetic expression.")
        tok = tokens[pos]
        if tok == "(":
            pos += 1
            val = parse_expr()
            if pos >= len(tokens) or tokens[pos] != ")":
                raise ValueError("Unbalanced parentheses.")
            pos += 1
            return val
        if _CALC_NUM_RE.fullmatch(tok):
            pos += 1
            return Decimal(tok)
        raise ValueError("Invalid primary token.")

    result = parse_expr()
    if pos != len(tokens) or not (1 <= binary_ops <= 24):
        raise ValueError("Invalid or incomplete arithmetic expression.")
    return result


def arithmetic(text: str) -> str | None:
    """Only convert complete expressions. Preserve operand order for subtraction."""
    if "[text_" in text:
        return None
    text = re.sub(
        r"^(?:what is|what's|how much is|calculate|compute|work out|evaluate|perform|do)\s+",
        "",
        text,
    )
    text = re.sub(r" (?:calculation )?in (?:the )?(?:calculator|calc)$", "", text)
    text = re.sub(
        rf"\b({'|'.join(TENS)})[ -]({'|'.join(SMALL[1:10])})\b",
        lambda m: str(NUMBERS[m[1]] + NUMBERS[m[2]]),
        text,
    )
    text = NUMBER_WORD.sub(lambda m: str(NUMBERS[m[0]]), text)
    # Expand only a complete percentage request, before the normal expression
    # checks. Multiplication followed by division works in Standard Calculator.
    if percent := re.fullmatch(rf"{NUM}\s*(?:%|per ?cent)\s*of\s*{NUM}", text):
        text = f"{percent[1]}*{percent[2]}/100"
    for pattern, op, reverse in [
        (rf"add {NUM} (?:to|and) {NUM}", "+", False),
        (rf"(?:subtract|take) {NUM} (?:away )?from {NUM}", "-", True),
        (rf"multiply {NUM} by {NUM}", "*", False),
        (rf"divide {NUM} by {NUM}", "/", False),
    ]:
        if m := re.fullmatch(pattern, text):
            a, b = m.groups()
            return b + op + a if reverse else a + op + b
    # "add 1+1" already includes the operator. Never discard a conflicting verb.
    if re.fullmatch(r"add [\d.(+\s)]+", text):
        text = text.removeprefix("add ")
    normalized = normalize_arithmetic_text(text)
    try:
        evaluate_arithmetic(normalized, allow_zero_division=True)
    except ValueError:
        return None
    return normalized


_NOISE_SPAN_WORDS = frozenset(
    {
        "anything",
        "something",
        "nothing",
        "everything",
        "window",
        "browser",
        "folder",
        "existing",
        "exisiting",
        "current",
        "running",
        "active",
    }
)


def _app_slot(text, apps):
    aliases = {alias: app for app, names in apps.items() for alias in names}
    pattern = (
        r"\b(?:"
        + "|".join(map(re.escape, sorted(aliases, key=len, reverse=True)))
        + r")\b"
    )
    found = re.findall(pattern, text)
    if not found:
        # Correct single-word and multi-word typos cleanly (e.g. "notpad", "task mananger").
        words = list(re.finditer(r"\b[a-z0-9']+\b", text))
        for width in (3, 2, 1):
            for idx in range(len(words) - width + 1):
                span_words = [m.group(0) for m in words[idx : idx + width]]
                phrase = " ".join(span_words)
                if phrase in _NOISE_SPAN_WORDS or any(
                    w in _NOISE_SPAN_WORDS for w in span_words
                ):
                    continue
                if width == 1 and len(phrase) < 5:
                    continue
                if width > 1 and not any(len(w) >= 5 for w in span_words):
                    continue
                matched_apps: dict[str, float] = {}
                for alias_name, app in aliases.items():
                    if width == 1 and " " in alias_name:
                        compact_alias = alias_name.replace(" ", "")
                        if DamerauLevenshtein.distance(compact_alias, phrase) <= 1:
                            matched_apps[app] = max(matched_apps.get(app, 0.0), 95.0)
                        continue
                    if width > 1 and " " not in alias_name:
                        continue
                    if len(alias_name) < 5 or phrase[0] != alias_name[0]:
                        continue
                    if width == 1 and DamerauLevenshtein.distance(alias_name, phrase) == 1:
                        matched_apps[app] = max(matched_apps.get(app, 0.0), 96.0)
                    elif width > 1:
                        score = float(fuzz.ratio(alias_name, phrase))
                        if score >= 86.0:
                            matched_apps[app] = max(matched_apps.get(app, 0.0), score)
                if len(matched_apps) == 1:
                    best_app = next(iter(matched_apps))
                    start = words[idx].start()
                    end = words[idx + width - 1].end()
                    text = text[:start] + "appname" + text[end:]
                    return text, apps[best_app][0]
        return text, None
    if len(found) > 1:
        raise RejectedCommand(AMBIGUOUS)
    app = aliases[found[0]]
    return re.sub(pattern, "appname", text), apps[app][0]


def _phrase(original, token, apps, menus):
    raw = original.strip(" ,.?!").replace("’", "'")
    clean = ENDING.sub("", POLITE.sub("", raw)).strip()
    text = clean.lower()
    if not text or QUESTION.search(text) or NON_REQUEST.search(text):
        raise RejectedCommand("Use a direct, supported command. No actions taken.")
    if expression := arithmetic(text):
        return "calculate " + expression
    if re.fullmatch(
        r"(?:perform|do|add|calculate|compute|evaluate) [\d(\[][\d .+*/×÷−x()\[\]-]*",
        text,
    ):
        raise RejectedCommand("Use a complete calculation, such as 1+1.")
    # Only a complete expression above can make "do ..." a direct command.
    if text.startswith("do "):
        raise RejectedCommand(AMBIGUOUS)
    if UNSAFE.search(text):
        raise DesktopError("Use a direct, supported command. No actions taken.")
    if text.startswith(("what ", "what's ", "how ", "could ", "can ", "maybe ")):
        raise RejectedCommand(AMBIGUOUS)
    for office_canon, noun_pat, app_pat in (
        (
            "microsoft powerpoint",
            r"(?:ppt|ppts|pptx|presentation|presentations|deck|decks|slide|slides)",
            r"(?:powerpoint|microsoft powerpoint|ms powerpoint|ppt|power point)",
        ),
        (
            "microsoft excel",
            r"(?:workbook|workbooks|spreadsheet|spreadsheets|sheet|sheets|xl)",
            r"(?:excel|microsoft excel|ms excel|xl)",
        ),
        (
            "microsoft word",
            r"(?:doc|docs|docx|document|documents)",
            r"(?:word|microsoft word|ms word|winword)",
        ),
    ):
        if m := re.fullmatch(
            rf"(?:(?:open|create|start|launch|make|add)(?: a| an)? )?"
            rf"(?:(?:new|fresh|blank|empty|another) )+{noun_pat}"
            rf"(?: (?:in|on|inside) (?P<app>{app_pat}))?",
            text,
        ):
            if m.group("app"):
                verb_prefix = (
                    "open"
                    if re.match(r"^(?:open|create|start|launch|make|add)\b", text)
                    else "switch to"
                )
                return f"{verb_prefix} {office_canon} and new tab"
            if office_canon == "microsoft powerpoint" or re.search(
                r"\b(?:workbook|spreadsheet|xl|sheet|docx)\b", text
            ):
                return "new tab"
    if re.fullmatch(
        r"(?:(?:open|create|start|launch|make|add)(?: a| an)? )?(?:(?:new|fresh|blank|empty|another) )+one",
        text,
    ):
        return "new tab one"
    text, app = _app_slot(text, apps)
    menu = None
    if token and token.lower() in text:
        text = text.replace(token.lower(), "message").strip()
        text = re.sub(r"""["“'‘]message["”'’]""", "message", text)
    elif "message" in text or re.search(r"[\[\]]", text):
        raise DesktopError(AMBIGUOUS)
    elif re.search(
        r"\b(?:click|press|choose|hit|pick|open|show|select|menu)\b", text
    ) and (m := re.search(r"\b(?:" + "|".join(sorted(menus)) + r")\b", text)):
        menu = m[0]
        text = text[: m.start()] + "menuitem" + text[m.end() :]

    masked = re.sub(
        r"\b(?:(?:the|my|windows|existing|exisiting|current|currently|opened|open|running|active|foreground|background|installed|latest) )+appname(?:\s+(?:app|application|window|program|software))?\b",
        "appname",
        text,
    )
    masked = re.sub(r"\bappname\s+(?:app|application|window|program|software)\b", "appname", masked)
    if re.fullmatch(
        r"(?:(?:open|create|start|launch|make|add)(?: a| an)? )?(?:(?:new|fresh|blank|empty|another) )+(?:workbook|workbooks|spreadsheet|spreadsheets|sheet|sheets|document|documents|doc|docs|presentation|presentations|ppt|ppts|deck|decks|slide|slides|page|pages)(?: (?:in|on|inside) appname)?",
        masked,
    ):
        action, score, margin = "new_tab", 1.0, 1.0
    else:
        action, score, margin = load_intents().predict(masked)
    if action not in CUES or score < 0.43 or margin < 0.14:
        raise DesktopError(AMBIGUOUS)
    if masked != "appname" and not re.search(rf"\b(?:{CUES[action]})\b", text):
        raise DesktopError(AMBIGUOUS)
    if action == "new_tab" and not re.search(
        r"\b(?:tabs?|documents?|docs?|workbooks?|spreadsheets?|sheets?|presentations?|ppts?|decks?|slides?|pages?)\b",
        text,
    ):
        raise DesktopError(AMBIGUOUS)
    if action in {"previous_tab", "next_tab"} and not re.search(
        r"\b(?:tabs?|document)\b", text
    ):
        raise DesktopError(AMBIGUOUS)
    if action in {"snap_left", "snap_right"} and "tab" in text:
        raise DesktopError(AMBIGUOUS)
    if (
        action in {"minimize", "maximize", "restore", "snap_left", "snap_right"}
        and not app
    ):
        # A named but unsupported app must never become "the active window".
        known = load_intents().vocab
        extra = {
            "its",
            "current",
            "active",
            "side",
            "please",
            "larger",
            "size",
            "normal",
            "over",
        }
        if any(w not in known and w not in extra for w in re.findall(r"[a-z']+", text)):
            raise DesktopError("Name a supported application or say ‘this window’.")
    if ("message" in text) != (action == "type") or bool(menu) != (action == "click"):
        raise DesktopError(AMBIGUOUS)
    if action == "close":
        if not app:
            raise DesktopError("Name the app to close.")
        return f"close {app}"
    if action in {"open", "switch"}:
        if not app:
            raise DesktopError("Name the app to open or switch to.")
        if action == "open" and clean.lower() == f"open {app}":
            return clean
        return ("open " if action == "open" else "switch to ") + app
    if action == "type":
        if not token or app not in (None, "notepad"):
            raise DesktopError("Give the text to insert in Notepad.")
        if app == "notepad" and re.search(r"\b(?:new|fresh|blank) appname\b", text):
            return f"open notepad and type {token}"
        if not app and re.fullmatch(r'(?i)(?:type|write) "?\[TEXT_\d+\]"?', clean):
            return clean
        verb = "type " + token
    elif action == "click":
        verb = "click " + menu
    else:
        verb = action.replace("_", " ")
    if (
        app
        in {
            "microsoft excel",
            "excel",
            "ms excel",
            "xl",
            "microsoft word",
            "word",
            "ms word",
            "winword",
            "microsoft powerpoint",
            "powerpoint",
            "ms powerpoint",
            "ppt",
            "power point",
            "notepad",
            "np",
            "notepd",
        }
        and action == "new_tab"
        and re.match(r"^(?:open|create|start|launch|make|add)\b", text)
    ):
        return f"open {app} and {verb}"
    return f"switch to {app} and {verb}" if app else verb


def normalize_request(safe: str, token: str | None, apps, menus, native_apps) -> str:
    """Classify all clauses before any model or controller work."""
    text = correct_command_typos(re.sub(r"\s+", " ", safe).strip().replace("’", "'"))
    if NON_REQUEST.search(text) or QUESTION.search(POLITE.sub("", text)):
        raise RejectedCommand("Use a direct, supported desktop command.")
    # Keep the 'and' of an addition inside the expression, even after an app launch.
    text = re.sub(
        r"\b(add (?:\d+(?:\.\d+)?|[a-z]+(?:[ -][a-z]+)?)) and (?=\w+)",
        r"\1 to ",
        text,
        flags=re.I,
    )
    pieces = re.split(
        r"\s*(?:,\s*(?:and )?(?:then|after that|afterwards|next) |;|\s+(?:and then|and after that|after that|afterwards|followed by|then|next|and|n|&)\s+)\s*",
        text,
        flags=re.I,
    )
    if len(pieces) > 8:
        raise DesktopError(AMBIGUOUS)
    phrases = [_phrase(part, token, apps, menus) for part in pieces]
    context_apps = (
        "powerpoint",
        "excel",
        "word",
        "notepad",
        "chrome",
        "edge",
        "brave",
        "firefox",
        "explorer",
    )
    has_blank_context = False
    for index, phrase in enumerate(phrases):
        if phrase == "new tab one":
            if not has_blank_context:
                raise DesktopError(AMBIGUOUS)
            phrases[index] = "new tab"
        elif any(
            apps[k][0] in phrase.lower() for k in context_apps if k in apps
        ):
            has_blank_context = True
    if len(pieces) == 1 and phrases == ["new tab"]:
        if re.search(
            r"\b(?:ppt|ppts|pptx|presentation|presentations|deck|decks|slide|slides)\b",
            text,
            re.I,
        ):
            return "open microsoft powerpoint and new tab"
        if re.search(
            r"\b(?:workbook|workbooks|spreadsheet|spreadsheets|sheet|sheets|xl|xlsx)\b",
            text,
            re.I,
        ):
            return "open microsoft excel and new tab"
        if re.search(r"\bdocx\b", text, re.I):
            return "open microsoft word and new tab"
    # Catalog launches can open a browser. Do not treat that browser as the
    # named native application's editor or apply follow-up actions to it.
    for index, phrase in enumerate(phrases):
        for key in apps.keys() - native_apps.keys():
            if phrase.lower().split(" and ", 1)[0] in {
                prefix + apps[key][0] for prefix in ("open ", "switch to ", "close ")
            }:
                if len(phrases) == 1 and phrase.lower() == f"switch to {apps[key][0]}":
                    phrases[index] = f"open {apps[key][0]}"
                elif (
                    len(phrases) != 1 or not phrase.lower().startswith(("open ", "close "))
                ):
                    raise DesktopError(
                        "Open that app by itself before requesting another action."
                    )
    return " and ".join(phrases)
