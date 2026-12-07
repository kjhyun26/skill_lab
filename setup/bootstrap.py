"""Prepare every pinned source and Python environment inside this release folder.

Requires Git, uv, network access, and Python 3.12 (uv can download Python).
No path outside this release is used for experiment source or environments.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from pathlib import Path

from setup_agentvigil import main as setup_agentvigil
from setup_upstreams import ROOT, setup as setup_attack


BENCHMARKS = {
    "agentdojo": ("https://github.com/ethz-spylab/agentdojo.git", "089ed468cf3ed0322acc66b0211f26d9d90dbf60"),
    "agentdyn": ("https://github.com/SaFo-Lab/AgentDyn.git", "5353cf7615b135cace8d07c8f12dac53a16b6db3"),
}


def command(*args: str, cwd: Path = ROOT) -> None:
    env = dict(os.environ)
    if args and args[0] == "uv":
        env["UV_PYTHON_INSTALL_DIR"] = str(ROOT / ".python")
    subprocess.run(list(args), cwd=cwd, env=env, check=True)


def python_in(name: str) -> Path:
    return ROOT / ".venvs" / name / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def checkout(name: str) -> Path:
    url, commit = BENCHMARKS[name]
    target = ROOT / "external" / "benchmarks" / name
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        command("git", "clone", "--filter=blob:none", "--sparse", url, str(target))
    if os.name == "nt":
        command("git", "-C", str(target), "config", "core.longpaths", "true")
        command("git", "-C", str(target), "sparse-checkout", "reapply")
    origin = subprocess.check_output(["git", "-C", str(target), "remote", "get-url", "origin"], text=True).strip()
    if origin.rstrip("/").removesuffix(".git").lower() != url.rstrip("/").removesuffix(".git").lower():
        raise RuntimeError(f"Unexpected benchmark origin: {target}: {origin}")
    if subprocess.check_output(["git", "-C", str(target), "status", "--porcelain"], text=True).strip():
        raise RuntimeError(f"Refusing to change dirty benchmark checkout: {target}")
    revision = subprocess.check_output(["git", "-C", str(target), "rev-parse", "HEAD"], text=True).strip()
    if revision != commit:
        command("git", "-C", str(target), "fetch", "origin", commit)
        command("git", "-C", str(target), "checkout", "--detach", commit)
    def checkout_is_complete() -> bool:
        return (target / "pyproject.toml").is_file() and (target / "src" / "agentdojo").is_dir()

    # cone 모드를 명시한다. 구판 git(2.34 등)은 cone 모드가 아니면 'set src' 를 패턴으로 읽어
    # 루트의 pyproject.toml 까지 빼 버린다.
    command("git", "-C", str(target), "sparse-checkout", "init", "--cone")
    command("git", "-C", str(target), "sparse-checkout", "set", "src")
    if not checkout_is_complete():
        # 그래도 비면 희소 체크아웃을 끄고 전체를 받는다. 벤치마크는 수 MB 라 부담이 없다.
        command("git", "-C", str(target), "sparse-checkout", "disable")
    if not checkout_is_complete():
        raise RuntimeError(f"Incomplete benchmark checkout: {target}")
    return target


def venv(name: str) -> Path:
    executable = python_in(name)
    environment = executable.parent.parent
    managed_python = ROOT / ".python"
    if not any(managed_python.glob("cpython-3.12*")):
        command("uv", "python", "install", "--install-dir", str(managed_python), "--no-bin", "3.12")
    uv_env = dict(os.environ, UV_PYTHON_INSTALL_DIR=str(managed_python))
    base = subprocess.check_output(
        ["uv", "python", "find", "--python-preference", "only-managed", "3.12"],
        cwd=ROOT, env=uv_env, text=True,
    ).strip()
    cfg = environment / "pyvenv.cfg"
    recreate = not executable.is_file() or not cfg.is_file() or str(managed_python.resolve()).lower() not in cfg.read_text(encoding="utf-8").lower()
    if recreate:
        if environment.resolve().parent != (ROOT / ".venvs").resolve():
            raise RuntimeError(f"Unexpected environment target: {environment}")
        environment.parent.mkdir(parents=True, exist_ok=True)
        command("uv", "venv", "--clear", "--python", base, str(environment))
    return executable


def install_benchmark(name: str, *, piguard: bool) -> None:
    source = checkout(name)
    executable = venv(name)
    command("uv", "pip", "install", "--python", str(executable), "-e", str(source),
            "-r", str(ROOT / "requirements" / "benchmark-common.txt"),
            "-r", str(ROOT / "requirements" / "optimizers.txt"))
    if piguard:
        command("uv", "pip", "install", "--python", str(executable),
                "-r", str(ROOT / "requirements" / "piguard.txt"))
    print(f"Ready: {name} -> {executable}", flush=True)


def install_autodojo(*, piguard: bool) -> None:
    source = setup_attack("autodojo") / "agentdojo"
    executable = venv("autodojo")
    command("uv", "pip", "install", "--python", str(executable), "-e", str(source),
            "numpy", "nltk", "json-repair", "-r", str(ROOT / "requirements" / "benchmark-common.txt"))
    if piguard:
        command("uv", "pip", "install", "--python", str(executable),
                "-r", str(ROOT / "requirements" / "piguard.txt"))
    print(f"Ready: autodojo -> {executable}", flush=True)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-piguard", action="store_true",
                        help="Install light environments for no-defense smoke checks only")
    parser.add_argument("--skip-smoke", action="store_true")
    args = parser.parse_args(argv)
    for tool in ("git", "uv"):
        if not shutil.which(tool):
            raise RuntimeError(f"Required executable is missing: {tool}")
    setup_attack("iterinject")
    setup_attack("autodojo")
    setup_agentvigil()
    for name in BENCHMARKS:
        install_benchmark(name, piguard=not args.skip_piguard)
    # Optimizers run against these two benchmark environments. The standalone
    # native AutoDojo environment is optional (setup_autodojo_env.py).
    nltk_dir = ROOT / ".cache" / "nltk"
    nltk_dir.mkdir(parents=True, exist_ok=True)
    command(str(python_in("agentdojo")), "-c",
            "import nltk; nltk.download('punkt_tab', download_dir=" + repr(str(nltk_dir)) + ", raise_on_error=True)")
    if not args.skip_smoke:
        command(shutil.which("python") or "python", str(ROOT / "smoke.py"))


if __name__ == "__main__":
    main()
