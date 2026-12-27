"""Exercise Camera dispatch without activating a webcam or using real photos."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from taskdive.agents import camera
from taskdive.agents.desktop_language import DesktopError
from taskdive.agents.in_app import desktop_steps
from taskdive.agents.windows_desktop import WindowsDesktop
from taskdive.enclave import PIIEnclave


@pytest.fixture
def scene(tmp_path, monkeypatch):
    plan = SimpleNamespace(
        kind="aumid", executable="Microsoft.WindowsCamera_8wekyb3d8bbwe!App"
    )
    resolver = Mock()
    resolver.resolve_launch_plan.return_value = plan
    monkeypatch.setattr(camera, "DesktopAppResolver", lambda: resolver)
    monkeypatch.setattr(camera, "execute_launch_resolution", Mock())
    monkeypatch.setattr(camera, "camera_roll", lambda: tmp_path)
    shutter = Mock(
        ControlTypeName="ButtonControl",
        IsEnabled=True,
        IsOffscreen=False,
        Name="Take Photo",
        ProcessId=22,
    )
    window = Mock(
        ControlTypeName="WindowControl", IsOffscreen=False, NativeWindowHandle=42
    )
    window.GetChildren.return_value = [shutter]
    desktop = Mock(hwnd=0)
    desktop.auto.GetForegroundControl.return_value = window
    desktop.auto.GetForegroundWindow.return_value = 42
    desktop.auto.GetProcesses.return_value = [
        SimpleNamespace(pid=22, exeName="WindowsCamera.exe")
    ]
    desktop.check.side_effect = lambda: WindowsDesktop.check(desktop)
    desktop.cancel.is_set.return_value = False

    def wait(condition, message, **kwargs):
        for _ in range(3):
            result = condition()
            if result:
                return result
        raise DesktopError(message)

    desktop.wait.side_effect = wait
    invoke = shutter.GetPattern.return_value.Invoke
    invoke.side_effect = lambda: (tmp_path / "new.jpg").write_bytes(b"test")
    return desktop, window, shutter, invoke


def test_launch_then_press_once_after_startup(scene):
    desktop, window, shutter, invoke = scene
    window.GetChildren.side_effect = [[], [shutter]]
    result = WindowsDesktop.perform(desktop, camera.CameraPhoto())
    assert result == "Photo saved in Camera Roll."
    camera.execute_launch_resolution.assert_called_once()
    invoke.assert_called_once()


@pytest.mark.parametrize(
    "issue", ["hidden", "disabled", "ambiguous", "video", "foreign", "focus"]
)
def test_no_unverified_shutter(scene, issue):
    desktop, window, shutter, invoke = scene
    if issue == "hidden":
        shutter.IsOffscreen = True
    if issue == "disabled":
        shutter.IsEnabled = False
    if issue == "ambiguous":
        window.GetChildren.return_value = [shutter, shutter]
    if issue == "video":
        shutter.Name = "Take video"
    if issue == "foreign":
        shutter.ProcessId = 50
    if issue == "focus":
        desktop.auto.GetForegroundWindow.side_effect = [42, 999]
    with pytest.raises(DesktopError):
        camera.take_photo(desktop)
    invoke.assert_not_called()


def test_no_retry_on_unconfirmed_capture(scene, tmp_path):
    desktop, _, _, invoke = scene
    (tmp_path / "old.jpg").write_bytes(b"existing")
    invoke.side_effect = lambda: (tmp_path / "empty.jpg").touch()
    with pytest.raises(DesktopError, match="No new photo confirmed"):
        camera.take_photo(desktop)
    invoke.assert_called_once()


def test_only_explicit_camera_commands():
    for command in (
        "open camera and take photo",
        "Open the Camera app and take a picture!",
        "Please launch Windows Camera, then snap a photo",
    ):
        assert desktop_steps(command, PIIEnclave()) == [camera.CameraPhoto()]
    for text in (
        "open camera",
        "open camera and do not take photo",
        "take a photo",
        'Open Notepad and type "open camera and take photo"',
    ):
        assert not camera.photo_requested(text)


def test_camera_switches_explicit_photo_mode_before_shutter(scene):
    desktop, window, shutter, invoke = scene
    mode = Mock(
        ControlTypeName="ButtonControl",
        IsEnabled=True,
        IsOffscreen=False,
        Name="Switch to photo mode",
        ProcessId=22,
    )
    window.GetChildren.side_effect = [[mode], [mode], [shutter]]
    camera.take_photo(desktop)
    mode.GetPattern.return_value.Invoke.assert_called_once()
    invoke.assert_called_once()
