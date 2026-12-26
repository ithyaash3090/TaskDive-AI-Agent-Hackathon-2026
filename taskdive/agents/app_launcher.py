"""Universal desktop application discovery with installed-browser web fallback."""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field
from rapidfuzz import fuzz

if sys.platform == "win32":
    import winreg
else:  # pragma: no cover - non-Windows hosts
    winreg = None  # type: ignore[assignment]

_CATALOG_PATH = Path(__file__).with_name("app_catalog.json")
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .+_()-]{0,79}$")
_FLAG_TOKEN_RE = re.compile(r"(?:^|\s)[-/][A-Za-z0-9]")
_FORBIDDEN_CHARS = frozenset({'&', '|', ';', '>', '<', '`', '$', '\n', '\r', '"', "'"})
_IN_BROWSER_RE = re.compile(r"^(?P<app>.+?)\s+(?:in|on|via)\s+(?P<browser>.+)$", re.IGNORECASE)

_BUILTIN_SAFE_EXES = frozenset(
    {
        "notepad.exe",
        "calc.exe",
        "mspaint.exe",
        "explorer.exe",
        "write.exe",
        "taskmgr.exe",
    }
)


class AppLaunchError(ValueError):
    """Raised when a desktop launch target is unsafe or cannot be resolved."""


class LaunchResolution(BaseModel):
    """Resolved native desktop app or browser web-app launch plan."""

    query: str
    display_name: str
    kind: Literal["exe", "lnk", "aumid", "browser_url"]
    found_native: bool
    executable: str
    args: list[str] = Field(default_factory=list)
    browser_name: str | None = None
    url: str | None = None


@lru_cache(maxsize=1)
def _load_catalog() -> dict[str, Any]:
    raw = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Invalid app_catalog.json structure.")
    return raw


def _normalize_label(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return " ".join(cleaned.split())


@lru_cache(maxsize=1)
def catalog_hosts() -> dict[str, str]:
    """Map bare HTTPS hostnames back to the first matching catalog entry."""
    hosts = {}
    for name, entry in _load_catalog()["web_fallbacks"].items():
        url = urlsplit(entry["url"])
        if url.scheme == "https" and url.hostname:
            hosts.setdefault(url.hostname.removeprefix("www."), name)
    return hosts


def is_safe_app_launch_target(app_name: str | None) -> bool:
    """Validate that an app launch target is a benign desktop/web-app name."""
    if not app_name:
        return False
    stripped = app_name.strip()
    if not stripped or len(stripped) > 80:
        return False
    if any(ch in _FORBIDDEN_CHARS for ch in stripped):
        return False
    lowered = stripped.lower()
    if (
        "://" in lowered
        or "www." in lowered
        or ".." in stripped
        or "\\" in stripped
        or re.match(r"^[A-Za-z]:", stripped)
        or _FLAG_TOKEN_RE.search(stripped)
    ):
        return False
    if not _SAFE_NAME_RE.match(stripped):
        return False

    blocked = frozenset(_load_catalog().get("blocked_binaries", []))
    tokens = re.findall(r"[a-z0-9_.-]+", lowered)
    return all(
        tok not in blocked and tok.removesuffix(".exe") not in blocked
        for tok in tokens
    )


def _default_start_menu_dirs() -> tuple[Path, ...]:
    if sys.platform != "win32":
        return ()
    candidates = [
        Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.environ.get("USERPROFILE", "")) / "Desktop",
        Path(os.environ.get("PUBLIC", "")) / "Desktop",
    ]
    return tuple(path for path in candidates if str(path) and path.is_dir())


def _default_program_dirs() -> tuple[Path, ...]:
    if sys.platform != "win32":
        return ()
    env_keys = ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")
    dirs: list[Path] = []
    for key in env_keys:
        val = os.environ.get(key)
        if val:
            base = Path(val)
            if base.is_dir():
                dirs.append(base)
            if key == "LOCALAPPDATA" and (base / "Programs").is_dir():
                dirs.append(base / "Programs")
    return tuple(dirs)


def _default_registry_app_path(exe_name: str) -> str | None:
    if sys.platform != "win32" or winreg is None:
        return None
    normalized = exe_name if exe_name.lower().endswith(".exe") else f"{exe_name}.exe"
    subkey = f"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\{normalized}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, subkey) as key:
                value, _ = winreg.QueryValueEx(key, None)
                if isinstance(value, str):
                    candidate = value.strip().strip('"')
                    if candidate and Path(candidate).is_file():
                        return candidate
        except OSError:
            continue
    return None


def _default_start_apps() -> dict[str, str]:
    if sys.platform != "win32":
        return {}
    proc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress",
        ],
        capture_output=True,
        text=True,
        timeout=4.0,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return {}
    try:
        parsed = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {}
    rows = [parsed] if isinstance(parsed, dict) else parsed
    if not isinstance(rows, list):
        return {}
    mapping: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("Name") or "").strip()
        app_id = str(row.get("AppID") or "").strip()
        if name and app_id:
            mapping.setdefault(name, app_id)
    return mapping


def _match_named_entry(
    candidates: Sequence[str],
    entries: dict[str, Any],
) -> tuple[str, Any] | None:
    """Match candidate names against installed entry keys (exact -> prefix -> fuzzy)."""
    if not entries:
        return None
    norm_entries = [(_normalize_label(key), key, val) for key, val in entries.items()]
    norm_candidates = [_normalize_label(c) for c in candidates if _normalize_label(c)]

    for cand in norm_candidates:
        for norm_key, raw_key, val in norm_entries:
            if norm_key == cand:
                return raw_key, val

    for cand in norm_candidates:
        for norm_key, raw_key, val in norm_entries:
            if norm_key.startswith(f"{cand} "):
                return raw_key, val

    best_score = 88.0
    best_match: tuple[str, Any] | None = None
    for cand in norm_candidates:
        for norm_key, raw_key, val in norm_entries:
            score = float(fuzz.token_sort_ratio(cand, norm_key))
            if score >= best_score:
                best_score = score
                best_match = (raw_key, val)
    return best_match


class DesktopAppResolver:
    """Discovers locally installed desktop apps and installed-browser fallbacks."""

    def __init__(
        self,
        *,
        start_menu_dirs: Sequence[Path] | None = None,
        program_dirs: Sequence[Path] | None = None,
        which_fn: Callable[[str], str | None] | None = None,
        registry_app_path_fn: Callable[[str], str | None] | None = None,
        start_apps_provider: Callable[[], dict[str, str]] | None = None,
    ) -> None:
        self._catalog = _load_catalog()
        self._start_menu_dirs = (
            tuple(start_menu_dirs)
            if start_menu_dirs is not None
            else _default_start_menu_dirs()
        )
        self._program_dirs = (
            tuple(program_dirs)
            if program_dirs is not None
            else _default_program_dirs()
        )
        self._which = which_fn or shutil.which
        self._registry_lookup = registry_app_path_fn or _default_registry_app_path
        self._start_apps_provider = start_apps_provider or _default_start_apps
        self._lnk_cache: dict[str, str] | None = None
        self._start_apps_cache: dict[str, str] | None = None

    def _scan_lnk_shortcuts(self) -> dict[str, str]:
        if self._lnk_cache is not None:
            return self._lnk_cache
        shortcuts: dict[str, str] = {}
        for directory in self._start_menu_dirs:
            if not directory.is_dir():
                continue
            for path in sorted(directory.rglob("*.lnk")):
                if "uninstall" in path.stem.lower():
                    continue
                shortcuts.setdefault(path.stem, str(path))
        self._lnk_cache = shortcuts
        return shortcuts

    def _get_start_apps(self) -> dict[str, str]:
        if self._start_apps_cache is None:
            self._start_apps_cache = self._start_apps_provider() or {}
        return self._start_apps_cache

    def _find_browser_spec(self, query: str) -> dict[str, Any] | None:
        norm = _normalize_label(query)
        for browser in self._catalog.get("browsers", []):
            aliases = [_normalize_label(a) for a in browser.get("aliases", [])]
            if norm in aliases or norm == _normalize_label(browser.get("display", "")):
                return browser
        return None

    def _resolve_browser_exe(self, browser: dict[str, Any]) -> str | None:
        for exe in browser.get("exes", []):
            found = self._which(exe) or self._registry_lookup(exe)
            if found:
                return found
        for root in self._program_dirs:
            for rel in browser.get("relative_paths", []):
                candidate = root / rel
                if candidate.is_file():
                    return str(candidate)
        return None

    def find_available_browser(
        self, preferred: str | None = None, *, strict: bool = False
    ) -> tuple[str, str] | None:
        """Return (display_name, executable_path) for an installed desktop browser."""
        browsers: list[dict[str, Any]] = list(self._catalog.get("browsers", []))
        if preferred:
            preferred_spec = self._find_browser_spec(preferred)
            if preferred_spec is not None:
                if strict:
                    browsers = [preferred_spec]
                else:
                    browsers = [
                        preferred_spec,
                        *[b for b in browsers if b.get("id") != preferred_spec.get("id")],
                    ]
            elif strict:
                return None

        for browser in browsers:
            exe_path = self._resolve_browser_exe(browser)
            if exe_path:
                return str(browser["display"]), exe_path
        return None

    def _find_native_app(
        self, query: str, extra_names: Sequence[str] = ()
    ) -> LaunchResolution | None:
        aliases: dict[str, str] = self._catalog.get("native_aliases", {})
        norm_query = _normalize_label(query)
        candidate_names: list[str] = [query.strip()]
        if norm_query in aliases:
            candidate_names.append(aliases[norm_query])
        for name in extra_names:
            if name not in candidate_names:
                candidate_names.append(name)

        browser_spec = self._find_browser_spec(query)
        if browser_spec is not None:
            resolved_browser = self.find_available_browser(preferred=query, strict=True)
            if resolved_browser is not None:
                display, exe_path = resolved_browser
                return LaunchResolution(
                    query=query,
                    display_name=display,
                    kind="exe",
                    found_native=True,
                    executable=exe_path,
                    browser_name=display,
                )

        exe_candidates: list[str] = []
        for cand in candidate_names:
            compact = cand.strip()
            if compact.lower().endswith(".exe"):
                exe_candidates.append(compact)
            elif " " not in compact:
                exe_candidates.append(f"{compact}.exe")

        for exe in exe_candidates:
            resolved = self._which(exe) or self._registry_lookup(exe)
            if resolved:
                return LaunchResolution(
                    query=query,
                    display_name=Path(resolved).stem,
                    kind="exe",
                    found_native=True,
                    executable=resolved,
                )
            if exe.lower() in _BUILTIN_SAFE_EXES:
                return LaunchResolution(
                    query=query,
                    display_name=Path(exe).stem,
                    kind="exe",
                    found_native=True,
                    executable=exe,
                )

        lnk_match = _match_named_entry(candidate_names, self._scan_lnk_shortcuts())
        if lnk_match is not None:
            display, lnk_path = lnk_match
            return LaunchResolution(
                query=query,
                display_name=display,
                kind="lnk",
                found_native=True,
                executable=lnk_path,
            )

        start_match = _match_named_entry(candidate_names, self._get_start_apps())
        if start_match is not None:
            display, app_id = start_match
            return LaunchResolution(
                query=query,
                display_name=display,
                kind="aumid",
                found_native=True,
                executable=app_id,
            )

        return None

    def resolve_launch_plan(self, app_name: str) -> LaunchResolution:
        """Resolve an app name to a native desktop launch or installed-browser web URL."""
        if not is_safe_app_launch_target(app_name):
            raise AppLaunchError(f"Unsupported desktop launch target '{app_name}'.")

        raw_query = app_name.strip()
        target_part = raw_query
        preferred_browser: str | None = None

        in_match = _IN_BROWSER_RE.match(raw_query)
        if in_match:
            maybe_browser = in_match.group("browser").strip()
            if self._find_browser_spec(maybe_browser) is not None:
                target_part = in_match.group("app").strip()
                preferred_browser = maybe_browser

        web_fallbacks: dict[str, dict[str, Any]] = self._catalog.get("web_fallbacks", {})
        # A site name or catalog hostname explicitly asks for the browser,
        # even on machines with a similarly named desktop app installed.
        site = re.sub(r" (?:website|site)$", "", target_part, flags=re.I)
        norm_target = _normalize_label(site)
        explicit_site = site != target_part
        if site.casefold() in catalog_hosts():
            norm_target = catalog_hosts()[site.casefold()]
            explicit_site = True
        fallback = web_fallbacks.get(norm_target)

        if fallback is not None:
            native_names = list(fallback.get("native_names", []))
            if not explicit_site and not preferred_browser and not fallback.get("prefer_browser", False):
                native = self._find_native_app(target_part, extra_names=native_names)
                if native is not None:
                    return native

            browser = self.find_available_browser(preferred=preferred_browser)
            if browser is not None:
                browser_display, browser_exe = browser
                url = str(fallback["url"])
                return LaunchResolution(
                    query=raw_query,
                    display_name=str(fallback.get("display") or target_part),
                    kind="browser_url",
                    found_native=False,
                    executable=browser_exe,
                    args=[url],
                    browser_name=browser_display,
                    url=url,
                )
            raise AppLaunchError(
                f"'{target_part}' desktop app is not installed and no supported "
                "browser (Chrome, Edge, Brave, Firefox, Opera, Vivaldi) was found."
            )

        native = self._find_native_app(target_part)
        if native is not None:
            return native

        raise AppLaunchError(
            f"Desktop app '{raw_query}' is not installed on this machine and has "
            "no configured web fallback."
        )


def execute_launch_resolution(resolution: LaunchResolution) -> None:
    """Dispatch a validated LaunchResolution via OS-safe non-shell launch."""
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    if resolution.kind == "lnk":
        if sys.platform != "win32":
            raise AppLaunchError(".lnk shortcuts are only supported on Windows.")
        os.startfile(resolution.executable)
        return
    if resolution.kind == "aumid":
        if sys.platform != "win32":
            raise AppLaunchError("AppsFolder AUMID launches require Windows.")
        subprocess.Popen(
            ["explorer.exe", f"shell:AppsFolder\\{resolution.executable}"],
            shell=False,
            creationflags=flags,
        )
        return
    subprocess.Popen(
        [resolution.executable, *resolution.args],
        shell=False,
        creationflags=flags,
    )


def catalog_app_aliases() -> dict[str, tuple[str, ...]]:
    """Return normalized desktop/web app keys and aliases from app_catalog.json."""
    catalog = _load_catalog()
    result: dict[str, list[str]] = {}
    for key, entry in catalog.get("web_fallbacks", {}).items():
        canon = _normalize_label(key)
        names = [canon, *(_normalize_label(n) for n in entry.get("native_names", []))]
        result[canon] = [n for n in dict.fromkeys(names) if n]
    for alias, target in catalog.get("native_aliases", {}).items():
        canon = _normalize_label(target.removesuffix(".exe"))
        bucket = result.setdefault(canon, [canon])
        norm_alias = _normalize_label(alias)
        if norm_alias and norm_alias not in bucket:
            bucket.append(norm_alias)
    return {k: tuple(v) for k, v in result.items() if k and v}


_PROTECTED_PROCESS_STEMS = frozenset({"antigravity", "code", "taskdive", "python", "pythonw"})


def _enumerate_win32_windows() -> list[tuple[int, str, str]]:
    """Return list of (hwnd, title, process_exe_stem) for visible Win32 windows."""
    if sys.platform != "win32":
        return []
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    rows: list[tuple[int, str, str]] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return True
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        stem = ""
        if pid.value:
            proc = kernel32.OpenProcess(0x1000, False, pid.value)
            if proc:
                try:
                    exe_buf = ctypes.create_unicode_buffer(520)
                    size = ctypes.c_ulong(520)
                    if kernel32.QueryFullProcessImageNameW(
                        proc, 0, exe_buf, ctypes.byref(size)
                    ):
                        stem = Path(exe_buf.value).stem.lower()
                finally:
                    kernel32.CloseHandle(proc)
        rows.append((int(hwnd), title, stem))
        return True

    user32.EnumWindows(_cb, 0)
    return rows


def _close_win32_hwnd(hwnd: int) -> bool:
    if sys.platform != "win32":
        return False
    user32 = ctypes.windll.user32
    ok = bool(user32.PostMessageW(int(hwnd), 0x0010, 0, 0))
    deadline = time.monotonic() + 1.2
    while time.monotonic() < deadline and user32.IsWindow(int(hwnd)):
        time.sleep(0.08)
    return ok


def close_desktop_app(
    app_name: str,
    *,
    windows_provider: Callable[[], list[tuple[int, str, str]]] | None = None,
    close_hwnd_fn: Callable[[int], bool] | None = None,
) -> str:
    """Safely close only windows matching app_name via WM_CLOSE (never blind Alt+F4)."""
    if not is_safe_app_launch_target(app_name):
        raise AppLaunchError(f"Unsupported desktop close target '{app_name}'.")

    catalog = _load_catalog()
    raw_query = app_name.strip()
    norm_query = _normalize_label(raw_query)

    stems: set[str] = {norm_query.replace(" ", "")}
    title_tokens: set[str] = {norm_query}
    alias_val = catalog.get("native_aliases", {}).get(norm_query)
    if alias_val:
        alias_norm = _normalize_label(alias_val.removesuffix(".exe"))
        stems.add(alias_norm.replace(" ", ""))
        title_tokens.add(alias_norm)
    for browser in catalog.get("browsers", []):
        b_aliases = {_normalize_label(a) for a in browser.get("aliases", [])}
        if norm_query in b_aliases or norm_query == _normalize_label(browser.get("display", "")):
            for exe in browser.get("exes", []):
                stems.add(exe.lower().removesuffix(".exe"))
            title_tokens.add(_normalize_label(browser.get("display", "")))
    web_entry = catalog.get("web_fallbacks", {}).get(norm_query)
    if web_entry:
        for native_name in web_entry.get("native_names", []):
            title_tokens.add(_normalize_label(native_name))

    allow_protected = bool(
        stems & _PROTECTED_PROCESS_STEMS
        or norm_query in {"vscode", "vs code", "visual studio code", "antigravity"}
    )
    windows = (windows_provider or _enumerate_win32_windows)()
    closer = close_hwnd_fn or _close_win32_hwnd

    matched: list[tuple[int, str]] = []
    for hwnd, title, stem in windows:
        title_norm = _normalize_label(title)
        if title_norm == "taskdive" or "taskdive spotlight" in title_norm:
            continue
        if not allow_protected and (
            stem in _PROTECTED_PROCESS_STEMS or "antigravity" in title_norm
        ):
            continue
        stem_hit = bool(stem and stem in stems)
        title_hit = any(
            tok and (tok == title_norm or tok in title_norm.split())
            for tok in title_tokens
        )
        if stem_hit or title_hit:
            matched.append((hwnd, title))

    if not matched:
        raise AppLaunchError(f"'{raw_query}' is not open.")

    for hwnd, _ in matched:
        closer(hwnd)
    return f"Closed {raw_query}"
