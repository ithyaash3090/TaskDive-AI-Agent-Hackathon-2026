"""Take one explicitly requested photo through the visible Windows Camera app."""

import ctypes
import re
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from taskdive.agents.app_controls import _activate, _refreshable, _scan
from taskdive.agents.app_launcher import DesktopAppResolver, execute_launch_resolution
from taskdive.agents.desktop_language import DesktopError

_CAMERA_APP = "Microsoft.WindowsCamera_8wekyb3d8bbwe!App"
_CAMERA_ROLL = UUID("ab5fb87b-7ce2-4f83-915d-550846c9537b")
_PHOTO = re.compile(
    r"(?:open|launch|start) (?:the )?(?:windows )?camera(?: app)?"
    r"(?:,? (?:and then|then|and) |, | to )(?:take|capture|snap|click) (?:a |one )?(?:photo|picture|pic)",
    re.I,
)


@dataclass(frozen=True)
class CameraPhoto:
    """A single shutter press. Opening Camera alone never creates this step."""


def photo_requested(text):
    return bool(_PHOTO.fullmatch(" ".join(text.split())))


def camera_roll():
    """Follow the Windows known folder even when Pictures is redirected."""
    folder = ctypes.c_wchar_p()
    guid = (ctypes.c_byte * 16).from_buffer_copy(_CAMERA_ROLL.bytes_le)
    try:
        # DONT_VERIFY also resolves the location before the first photo is saved.
        result = ctypes.windll.shell32.SHGetKnownFolderPath(
            ctypes.byref(guid), 0x4000, None, ctypes.byref(folder)
        )
        if result or not folder.value:
            raise DesktopError("Could not locate the Windows Camera Roll folder.")
        return Path(folder.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(folder)


def _photos(folder):
    try:
        return {
            file
            for file in folder.iterdir()
            if file.suffix.lower() in {".jpg", ".jpeg", ".heic", ".png", ".dng"}
        }
    except FileNotFoundError:
        return set()
    except OSError as exc:
        raise DesktopError("Could not read Camera Roll. Check folder access.") from exc


def _camera_process(desktop, control):
    return any(
        proc.pid == control.ProcessId and proc.exeName.casefold() == "windowscamera.exe"
        for proc in desktop.auto.GetProcesses(False)
    )


def take_photo(desktop):
    """Wait through startup, recheck focus, invoke once and verify a new file."""
    desktop.check()
    plan = DesktopAppResolver().resolve_launch_plan("camera")
    if plan.kind != "aumid" or plan.executable.casefold() != _CAMERA_APP.casefold():
        raise DesktopError("Could not identify Microsoft's Windows Camera app.")
    folder = camera_roll()
    desktop.check()
    execute_launch_resolution(plan)

    @_refreshable
    def find_button(allow_switch=True):
        desktop.check()
        window = desktop.auto.GetForegroundControl()
        if not window or not window.NativeWindowHandle:
            return None
        # Older Windows versions host the app under ApplicationFrameHost.
        # Check the button's actual owning process, not just the window title.
        shutters, modes = [], []
        for control in _scan(window, check=desktop.check):
            if control.ControlTypeName != "ButtonControl" or not control.IsEnabled:
                continue
            name = control.Name.strip().casefold()
            if re.fullmatch(
                r"take (?:a )?(?:photo|picture)(?: \(space(?:bar)?\))?", name
            ):
                if _camera_process(desktop, control):
                    shutters.append(control)
            elif (
                allow_switch
                and name in {"switch to photo mode", "switch to photo"}
                and _camera_process(desktop, control)
            ):
                modes.append(control)
        candidates = shutters or modes
        if len(candidates) != 1:
            return None
        desktop.hwnd = window.NativeWindowHandle
        desktop.app = "camera"
        desktop.check()
        return candidates[0], bool(shutters)

    button, ready = desktop.wait(
        find_button,
        "No ready photo shutter. Keep Camera in Photo mode and check camera permissions.",
        timeout=15,
        interval=0.2,
    )

    def guard():
        desktop.check()
        if not _camera_process(desktop, button):
            raise DesktopError("The Camera control changed. No photo taken.")

    if not ready:
        _activate(desktop, button, guard)
        button, _ = desktop.wait(
            lambda: find_button(allow_switch=False),
            "Camera did not switch to Photo mode.",
            timeout=6,
            interval=0.2,
        )
    before = _photos(folder)
    _activate(desktop, button, guard)

    def saved():
        for path in _photos(folder) - before:
            try:
                if path.is_file() and path.stat().st_size > 0:
                    return True
            except OSError:
                continue
        return False

    desktop.wait(
        saved,
        "Shutter pressed. Check Camera Roll before retrying. No new photo confirmed.",
        timeout=16,
        interval=0.3,
    )
    return "Photo saved in Camera Roll."
