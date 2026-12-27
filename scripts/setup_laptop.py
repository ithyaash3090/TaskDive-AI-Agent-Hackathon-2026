"""Install the local TaskDive environment, llama-server, and Qwen models."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
LOCAL_STATE_DIR = ROOT_DIR / ".taskdive"
LLAMA_BIN_DIR = LOCAL_STATE_DIR / "bin" / "llama"
MODELS_DIR = LOCAL_STATE_DIR / "models"

HF_MODEL_REPO = "Qwen/Qwen3-VL-4B-Instruct-GGUF"
MODEL_FILENAME = "Qwen3VL-4B-Instruct-Q4_K_M.gguf"
NLP_FILENAME = "qwen2.5-3b-instruct-q4_k_m.gguf"
NLP_SHA256 = "626b4a6678b86442240e33df819e00132d3ba7dddfe1cdc4fbb18e0a9615c62d"
MMPROJ_FILENAMES = {
    "q8": "mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf",
    "f16": "mmproj-Qwen3VL-4B-Instruct-F16.gguf",
}
VISION_SHA256 = {
    MODEL_FILENAME: "66358cb18bb6b3b1b6675aa412c7a88ef01d228f481184d13668e5201c730a0a",
    MMPROJ_FILENAMES["q8"]: "30ba2c7dd3127a4561b6cba9d13d0f711c91bdb38742e2f56d73c8cb596bd06d",
    MMPROJ_FILENAMES["f16"]: "256f3a43bd4205ffef48d6b92715e1e70b5b0e9aef06522584967513a9985331",
}
LLAMA_RELEASES_API = (
    "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=3"
)

REQUIRED_IMPORTS = (
    "fastapi",
    "uvicorn",
    "jinja2",
    "pydantic",
    "httpx",
    "mss",
    "cv2",
    "PIL",
    "numpy",
    "skimage",
    "onnxruntime",
    "rapidocr_onnxruntime",
    "pyautogui",
    "PyQt5",
    "customtkinter",
    "huggingface_hub",
)


@dataclass(frozen=True)
class HostProfile:
    """Detected hardware profile used to pick local inference defaults."""

    os_name: str
    arch: str
    backend: str
    vram_mb: int | None
    recommended_mmproj: str


def query_nvidia_vram_mb() -> int | None:
    """Return first NVIDIA GPU VRAM in MiB via nvidia-smi, or None if unavailable."""
    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        return None
    proc = subprocess.run(
        [
            nvidia_smi,
            "--query-gpu=memory.total",
            "--format=csv,noheader,nounits",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    first_line = proc.stdout.strip().splitlines()[0].strip()
    return int(first_line) if first_line.isdigit() else None


def has_vulkan_runtime() -> bool:
    """Check whether Vulkan loader DLL/shared library is present on host."""
    if platform.system() == "Windows":
        sys_root = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))
        return (sys_root / "System32" / "vulkan-1.dll").is_file()
    return shutil.which("vulkaninfo") is not None


def detect_host_profile(
    forced_backend: str = "auto",
    forced_mmproj: str = "auto",
) -> HostProfile:
    """Detect optimal llama.cpp backend (cuda/vulkan/cpu) and mmproj quantization."""
    os_name = platform.system()
    arch = platform.machine().lower()
    vram_mb = query_nvidia_vram_mb()

    if forced_backend != "auto":
        backend = forced_backend
    elif vram_mb is not None:
        backend = "cuda"
    elif has_vulkan_runtime():
        backend = "vulkan"
    else:
        backend = "cpu"

    if forced_mmproj != "auto":
        mmproj_tier = forced_mmproj
    elif vram_mb is not None and vram_mb >= 6000:
        mmproj_tier = "f16"
    else:
        mmproj_tier = "q8"

    return HostProfile(
        os_name=os_name,
        arch=arch,
        backend=backend,
        vram_mb=vram_mb,
        recommended_mmproj=mmproj_tier,
    )


def select_llama_asset_names(tag: str, backend: str) -> list[str]:
    """Select official ggml-org/llama.cpp Windows x64 archive names for backend."""
    if backend == "cuda":
        return [
            f"llama-{tag}-bin-win-cuda-12.4-x64.zip",
            "cudart-llama-bin-win-cuda-12.4-x64.zip",
        ]
    if backend == "vulkan":
        return [f"llama-{tag}-bin-win-vulkan-x64.zip"]
    return [f"llama-{tag}-bin-win-cpu-x64.zip"]


def install_python_requirements(include_dev: bool = False) -> None:
    """Install TaskDive Python dependencies into the active interpreter."""
    req_file = ROOT_DIR / (
        "requirements-dev.txt" if include_dev else "requirements.txt"
    )
    print(f"Installing Python packages from {req_file.name}...")
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-r", str(req_file)],
        check=True,
    )


def find_llama_server() -> Path | None:
    """Locate llama-server executable in PATH or local .taskdive/bin/llama."""
    in_path = shutil.which("llama-server")
    if in_path:
        return Path(in_path)
    exe_name = "llama-server.exe" if platform.system() == "Windows" else "llama-server"
    for candidate in LLAMA_BIN_DIR.rglob(exe_name):
        if candidate.is_file():
            return candidate
    return None


def install_llama_server(backend: str) -> Path:
    """Download and extract prebuilt llama.cpp binaries for Windows x64."""
    if platform.system() != "Windows":
        existing = find_llama_server()
        if existing:
            return existing
        raise RuntimeError(
            "Automated binary install supports Windows x64; install llama.cpp "
            "via your OS package manager (e.g. brew install llama.cpp)."
        )

    req = urllib.request.Request(
        LLAMA_RELEASES_API,
        headers={"User-Agent": "TaskDive-Setup/0.1"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        releases = json.loads(resp.read().decode("utf-8"))

    target_release = next(
        (r for r in releases if str(r.get("tag_name", "")).startswith("b")),
        releases[0],
    )
    tag = target_release["tag_name"]
    asset_map = {a["name"]: a["browser_download_url"] for a in target_release["assets"]}
    wanted_names = select_llama_asset_names(tag, backend)

    LLAMA_BIN_DIR.mkdir(parents=True, exist_ok=True)
    for asset_name in wanted_names:
        url = asset_map.get(asset_name)
        if not url:
            raise RuntimeError(
                f"Expected release asset '{asset_name}' not found in {tag}"
            )
        zip_path = LLAMA_BIN_DIR / asset_name
        print(f"Downloading {asset_name} ({tag})...")
        download_req = urllib.request.Request(
            url, headers={"User-Agent": "TaskDive-Setup/0.1"}
        )
        with urllib.request.urlopen(download_req, timeout=120) as src:
            zip_path.write_bytes(src.read())
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(LLAMA_BIN_DIR)
        zip_path.unlink(missing_ok=True)

    binary = find_llama_server()
    if not binary:
        raise RuntimeError("llama-server.exe was not found after archive extraction.")
    print(f"Installed llama-server at: {binary}")
    return binary


def download_qwen_vl_models(mmproj_tier: str, *, check_only=False) -> tuple[Path, Path]:
    """Reuse verified local vision weights without requiring a network connection."""
    paths = MODELS_DIR / MODEL_FILENAME, MODELS_DIR / MMPROJ_FILENAMES[mmproj_tier]
    for path in paths:
        if not path.exists() and not check_only:
            from huggingface_hub import hf_hub_download

            print(f"Downloading {path.name} from {HF_MODEL_REPO}...")
            hf_hub_download(repo_id=HF_MODEL_REPO, filename=path.name,
                            local_dir=str(MODELS_DIR))
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != VISION_SHA256[path.name]:
                raise RuntimeError(f"Unexpected SHA-256 for {path.name}. Check the download.")
    return paths


def install_spotlight():
    """Register the same hybrid launcher for ZIP and Git installations."""
    launcher = ROOT_DIR / "scripts/spotlight_launcher.py"
    python = ROOT_DIR / ".venv/Scripts/python.exe"
    if not python.is_file():
        raise RuntimeError("Create .venv in the project folder or run Setup-Spotlight.cmd.")
    subprocess.run([str(python), "-I", str(launcher.with_name("build_spotlight_host.py"))], check=True)
    host = python.with_name("TaskDive.exe")
    subprocess.run([str(host), "-I", str(launcher), "--worker", "bundled", "--check"], check=True)
    subprocess.run([str(python), "-I", str(launcher), "--install"], check=True)
    subprocess.Popen([str(host), "-I", str(launcher)],
                     cwd=ROOT_DIR, creationflags=subprocess.CREATE_NO_WINDOW)
    print("Hybrid Spotlight starts now and at sign-in. It checks GitHub main every 5 minutes.")


def verify_nlp_model(path: Path) -> None:
    """Reject incomplete or damaged planner downloads before starting the server."""
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != NLP_SHA256:
            raise RuntimeError(
                f"Unexpected SHA-256 for {path.name}. Check the download."
            )


def download_nlp_model() -> Path:
    """Resume a large Windows download and only expose verified weights."""
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    path = MODELS_DIR / NLP_FILENAME
    if path.exists():
        verify_nlp_model(path)
        return path

    print(f"Downloading Spotlight planner {NLP_FILENAME}...")
    curl = shutil.which("curl.exe") if platform.system() == "Windows" else None
    if curl:
        partial = path.with_suffix(".gguf.part")
        if not partial.exists() or partial.stat().st_size < 2_104_932_768:
            subprocess.run(
                [
                    curl,
                    "--fail",
                    "--location",
                    "--retry",
                    "4",
                    "--connect-timeout",
                    "30",
                    "--speed-limit",
                    "2500",
                    "--speed-time",
                    "90",
                    "--continue-at",
                    "-",
                    "--output",
                    str(partial),
                    f"https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/{NLP_FILENAME}?download=true",
                ],
                check=True,
            )
        verify_nlp_model(partial)
        partial.replace(path)
        return path

    from huggingface_hub import hf_hub_download

    path = Path(
        hf_hub_download(
            repo_id="Qwen/Qwen2.5-3B-Instruct-GGUF",
            filename=NLP_FILENAME,
            local_dir=str(MODELS_DIR),
        )
    )
    verify_nlp_model(path)
    return path


def run_environment_check(profile: HostProfile) -> int:
    """Verify installed Python packages, llama-server binary, and model weights."""
    modules = list(REQUIRED_IMPORTS)
    if platform.system() == "Windows":
        modules.append("uiautomation")

    missing = [mod for mod in modules if importlib.util.find_spec(mod) is None]
    llama_bin = find_llama_server()
    llm_path = MODELS_DIR / MODEL_FILENAME
    mmproj_name = MMPROJ_FILENAMES[profile.recommended_mmproj]
    mmproj_path = MODELS_DIR / mmproj_name
    any_mmproj = next(
        (
            MODELS_DIR / name
            for name in MMPROJ_FILENAMES.values()
            if (MODELS_DIR / name).is_file()
        ),
        None,
    )

    print("=== TaskDive Environment Check ===")
    print(
        f"Host: {profile.os_name} ({profile.arch}) | Backend: {profile.backend} | "
        f"VRAM MiB: {profile.vram_mb or 'shared/CPU'} | "
        f"Recommended mmproj: {profile.recommended_mmproj}"
    )
    print(
        "Python libs: " + ("OK" if not missing else f"MISSING ({', '.join(missing)})")
    )
    print(f"llama-server: {llama_bin if llama_bin else 'MISSING'}")
    print(f"VLM weights:  {llm_path if llm_path.is_file() else 'MISSING'}")
    print("Desktop NLP:  Ready (local IntentModel + rapidfuzz, 0 extra LLMs)")
    mmproj_label = any_mmproj if any_mmproj else f"MISSING ({mmproj_path.name})"
    print(f"mmproj file:  {mmproj_label}")

    if llama_bin and llm_path.is_file() and any_mmproj:
        ngl = "99" if profile.backend in {"cuda", "vulkan"} else "0"
        ctx = "2048" if profile.backend == "cpu" else "4096"
        fa = "off" if profile.backend == "cpu" else "on"
        batch = "256" if profile.backend == "cpu" else "512"
        ubatch = "128" if profile.backend == "cpu" else "256"
        print("\nLaunch command:")
        print(
            f'  "{llama_bin}" -m "{llm_path}" --mmproj "{any_mmproj}" '
            f"--host 127.0.0.1 --port 8080 -c {ctx} -ngl {ngl} "
            f"-fa {fa} -ctk q8_0 -ctv q8_0 -b {batch} -ub {ubatch} "
            "-np 1 --repeat-penalty 1.08"
        )
        return 0 if not missing else 1
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="TaskDive cross-laptop dependency, llama-server, and model setup."
    )
    parser.add_argument("--all", action="store_true", help="Run full local setup")
    parser.add_argument("--no-startup", action="store_true", help="Skip Spotlight launch and sign-in registration")
    parser.add_argument("--install-deps", action="store_true", help="Install pip deps")
    parser.add_argument("--dev", action="store_true", help="Include dev/CI deps")
    parser.add_argument(
        "--download-nlp",
        action="store_true",
        help="Download the Spotlight Qwen 3B planner",
    )
    parser.add_argument(
        "--install-llama", action="store_true", help="Download llama-server binary"
    )
    parser.add_argument(
        "--download-model",
        action="store_true",
        help="Download Qwen3-VL-4B-Instruct GGUF + mmproj",
    )
    parser.add_argument(
        "--backend",
        choices=["auto", "cuda", "vulkan", "cpu"],
        default="auto",
        help="Force inference backend instead of auto-detection",
    )
    parser.add_argument(
        "--mmproj",
        choices=["auto", "q8", "f16"],
        default="auto",
        help="Vision projector quantization tier",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify local libraries, binary, and models",
    )
    args = parser.parse_args()

    profile = detect_host_profile(args.backend, args.mmproj)
    do_any = any(
        [
            args.all,
            args.install_deps,
            args.install_llama,
            args.download_model,
            args.download_nlp,
            args.check,
        ]
    )
    if not do_any:
        parser.print_help()
        return 0

    if args.all or args.install_deps:
        install_python_requirements(include_dev=args.dev)
    if args.all or args.install_llama:
        install_llama_server(profile.backend)
    if args.all or args.download_model:
        download_qwen_vl_models(profile.recommended_mmproj)
    if args.download_nlp:
        download_nlp_model()
    if args.all or args.check:
        result = run_environment_check(profile)
        if not result and args.all and not args.no_startup and platform.system() == "Windows":
            install_spotlight()
        return result
    return 0


if __name__ == "__main__":
    sys.exit(main())
