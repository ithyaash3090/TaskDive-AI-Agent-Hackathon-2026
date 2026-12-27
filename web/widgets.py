"""Local discovery and exact command checks for the Workflows forms."""

import sys

from fastapi import HTTPException

from taskdive.agents.app_launcher import AppLaunchError, DesktopAppResolver
from taskdive.agents.desktop_language import DesktopError
from taskdive.agents.gmail import parse_gmail
from taskdive.agents.media_controls import parse_media
from taskdive.agents.personal import app_steps
from taskdive.agents.whatsapp import parse_whatsapp


def installed_apps():
    """Only expose supported app names, never local paths or web fallbacks."""
    if sys.platform != "win32":
        return []
    from taskdive.agents.windows_desktop import PROGRAMS, installed_program

    names = {
        "code": "Visual Studio Code",
        "explorer": "File Explorer",
        "powerpoint": "PowerPoint",
    }
    result = []
    for key in PROGRAMS:
        try:
            installed_program(key)
        except (DesktopError, OSError, KeyError):
            continue
        result.append(names.get(key, key.title()))
    resolver = DesktopAppResolver()
    for name in (
        "WhatsApp",
        "Spotify",
        "Slack",
        "Discord",
        "Teams",
        "Outlook",
        "OneNote",
        "Notion",
        "Figma",
        "ChatGPT",
        "Snipping Tool",
    ):
        try:
            app = app_steps("Open " + name)[0].value
            if resolver.resolve_launch_plan(app).found_native:
                result.append(name)
        except (AppLaunchError, DesktopError, OSError):
            continue
    return sorted(result)


def validate_widget(widget, command):
    """Reject ambiguous messages instead of silently changing their recipients."""
    if not widget:
        return
    try:
        if widget == "apps":
            app_steps(command)
            return
        if widget == "whatsapp":
            chat = parse_whatsapp(command)
            if chat:
                destination = "in" if chat.group else "to"
                platform = "WhatsApp Web" if chat.web else "WhatsApp"
                if (
                    command
                    == f'Send "{chat.text}" {destination} {chat.recipient} on {platform}'
                ):
                    return
        elif widget == "email":
            mail = parse_gmail(command)
            if mail:
                suffix = f' with subject "{mail.subject}"' if mail.subject else ""
                if (
                    command
                    == f'Open Gmail and send "{mail.text}" to {mail.recipient}{suffix}'
                ):
                    return
        elif widget == "media":
            media = parse_media(command)
            if (
                media
                and media.action == "track"
                and command == f'Open YouTube and play "{media.title}"'
            ):
                return
    except DesktopError as exc:
        raise HTTPException(422, str(exc)) from exc
    raise HTTPException(
        422, "Check the workflow fields. TaskDive could not verify this command."
    )
