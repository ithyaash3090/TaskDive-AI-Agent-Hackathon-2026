"""Compile operator-specified outcomes. Screen text never supplies instructions."""

from dataclasses import dataclass
import re

from taskdive.agents.desktop_language import (
    NON_REQUEST,
    QUESTION,
    UNSAFE,
    RejectedCommand,
)


@dataclass(frozen=True, repr=False)
class Goal:
    target: str
    mode: str = "navigate"
    field: str = ""
    value: str = ""


# Only the operator can supply field data. Do not infer a value from screen content.
SENSITIVE = re.compile(
    r"\b(?:pin|otp|passcode|password|token|secret|recovery|credential|security|"
    r"verification|two.factor|payment|credit card|admin|firewall|antivirus|"
    r"authentication|permissions?|consent|billing|transfer|purchase|connect|"
    r"sign in|log in|clear|reset|erase|discard|execute|shutdown|confirm|approve)\b",
    re.I,
)
SEPARATE = re.compile(
    r"(?:,? (?:and then|then|after that) |; *| and (?=(?:go to|navigate|switch|change|set|"
    r"open|show|choose|select|turn|enable|disable|expand|fill|click|tap|press|adjust|make)\b))"
    r'(?=(?:[^"]*"[^"]*")*[^"]*$)',
    re.I,
)


def goals(text):
    """Preserve order, negative switch states, label scope and quoted literals."""
    parts = SEPARATE.split(text.strip().rstrip(".!?"))
    if len(parts) > 8 or text.count('"') % 2:
        raise RejectedCommand("Use up to eight steps with complete quoted values.")
    result = []
    for part in parts:
        part = part.strip()
        part = re.sub(r"^(?:please |could you |can you )", "", part, flags=re.I)
        part = re.sub(
            r"^(?:take me to|bring me to|head to|visit) ", "go to ", part, flags=re.I
        )
        part = re.sub(
            r"^(?:make|put) (?:the )?(.+?) (dark|light|compact|on|off)$",
            r"set \1 to \2",
            part,
            flags=re.I,
        )
        part = re.sub(
            r"^(?:change|switch) (?:over )?to (.+)", r"choose \1", part, flags=re.I
        )
        part = re.sub(
            r'^(?:type|enter|put) "([^"]+)" (?:in|into) (?:the )?(.+)$',
            r'fill \2 with "\1"',
            part,
            flags=re.I,
        )
        intent = re.sub(r'"[^"]*"', "", part)
        if (
            not intent
            or NON_REQUEST.search(intent)
            or QUESTION.search(intent)
            or UNSAFE.search(intent)
            or SENSITIVE.search(intent)
        ):
            raise RejectedCommand("Use a direct, non-sensitive instruction in one app.")
        if m := re.fullmatch(r'(?:fill|set) (.+?) (?:with|to) "([^"]+)"', part, re.I):
            if len(m[1]) > 120 or len(m[2]) > 512:
                raise RejectedCommand("Use a shorter field name or value.")
            result.append(Goal(m[1], "fill", value=m[2]))
        elif m := re.fullmatch(
            r"(enable|disable|(?:turn|switch) (?:on|off)) (.+)", part, re.I
        ):
            mode = "off" if m[1].casefold().endswith(("disable", "off")) else "on"
            result.append(Goal(m[2], mode))
        elif m := re.fullmatch(
            r"(?:turn|switch|set) (.+?) (?:to )?(on|off)", part, re.I
        ):
            result.append(Goal(m[1], m[2].casefold()))
        elif m := re.fullmatch(
            r"(?:change|switch|set|adjust) (?:the )?(.+?) to (.+)", part, re.I
        ):
            if re.fullmatch(r"\d{1,4}(?:\.\d{1,2})?%?", m[2]):
                result.append(Goal(m[1], "range", value=m[2]))
            else:
                result.append(Goal(m[2], "choice", field=m[1]))
        elif m := re.fullmatch(r"(?:select|choose|pick) (.+)", part, re.I):
            result.append(Goal(m[1], "choice"))
        elif m := re.fullmatch(
            r"(?:go to|navigate to|open|view|show|switch to|expand|click|press|tap) (?:the )?(.+)",
            part,
            re.I,
        ):
            result.append(Goal(m[1]))
        elif len(parts) == 1 and not re.match(
            r"^(?:type|write|fill|set|enter|perform|calculate)\b", part, re.I
        ):
            result.append(Goal(part))
        else:
            raise RejectedCommand(
                "Name each destination, setting or field in this app."
            )
    return result
