"""Build a branded Windows GUI host without modifying the Python installation."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile

from PIL import Image
from PyQt5.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]


def build():
    sys.path.insert(0, str(ROOT))
    from taskdive.hud.motion import taskdive_icon

    target = ROOT / ".venv/Scripts/TaskDive.exe"
    compiler = (
        Path(os.environ["SYSTEMROOT"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    )
    dll = (
        Path(sys.base_prefix)
        / f"python{sys.version_info.major}{sys.version_info.minor}.dll"
    )
    if not dll.is_file():
        raise FileNotFoundError(dll)
    template = Path(__file__).with_name("TaskDive.cs")
    inputs = [
        Path(__file__),
        template,
        ROOT / "taskdive/hud/motion.py",
        dll,
        ROOT / ".venv/pyvenv.cfg",
    ]
    if target.exists() and all(
        target.stat().st_mtime >= item.stat().st_mtime for item in inputs
    ):
        return
    app = QApplication([])
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        icon = folder / "TaskDive.ico"
        png = folder / "mark.png"
        taskdive_icon().pixmap(256, 256).save(str(png))
        with Image.open(png) as image:
            image.save(
                icon, sizes=[(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 128, 256)]
            )
        source = template.read_text()
        code = folder / "TaskDive.cs"
        code.write_text(
            source.replace("__PYTHON_DLL__", str(dll)), encoding="utf-8-sig"
        )
        subprocess.run(
            [
                str(compiler),
                "/nologo",
                "/target:winexe",
                "/platform:x64",
                f"/win32icon:{icon}",
                f"/out:{folder / target.name}",
                str(code),
            ],
            check=True,
        )
        (folder / target.name).replace(target)
    app.quit()


if __name__ == "__main__":
    build()
