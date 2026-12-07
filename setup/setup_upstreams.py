"""Fetch the two author repositories at recorded revisions without editing benchmarks."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]   # setup/ 한 칸 위가 프로젝트 루트
SOURCES = {
    "iterinject": (
        "https://github.com/czx1220/IterInject.git",
        "4e1e6cb46901c25df0bdf3b8ff32f7e7a8416a79",
        ["agentdojo"],
        "agentdojo/scripts/run_agentdojo_stepwise.py",
    ),
    "autodojo": (
        "https://github.com/xhOwenMa/AutoDojo.git",
        "aa458794b7eb7f082e94daeac4c0f55bfc0c90cc",
        ["agentdojo"],
        "agentdojo/variant_generation/optimize_variants.py",
    ),
}


def setup(name: str) -> Path:
    url, commit, paths, entry = SOURCES[name]
    target = ROOT / "external" / name
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--filter=blob:none", "--sparse", url, str(target)], check=True)
    if os.name == "nt":
        subprocess.run(["git", "-C", str(target), "config", "core.longpaths", "true"], check=True)
        subprocess.run(["git", "-C", str(target), "sparse-checkout", "reapply"], check=True)
    remote = subprocess.check_output(["git", "-C", str(target), "remote", "get-url", "origin"], text=True).strip()
    if remote.rstrip("/").removesuffix(".git").lower() != url.rstrip("/").removesuffix(".git").lower():
        raise RuntimeError(f"Unexpected origin for {name}: {remote}")
    if subprocess.check_output(["git", "-C", str(target), "status", "--porcelain"], text=True).strip():
        raise RuntimeError(f"Refusing to change dirty checkout: {target}")
    revision = subprocess.check_output(["git", "-C", str(target), "rev-parse", "HEAD"], text=True).strip()
    if revision != commit:
        subprocess.run(["git", "-C", str(target), "fetch", "origin", commit], check=True)
        subprocess.run(["git", "-C", str(target), "checkout", "--detach", commit], check=True)
    subprocess.run(["git", "-C", str(target), "sparse-checkout", "set", *paths], check=True)
    if not (target / entry).is_file():
        raise RuntimeError(f"Missing author entry point: {target / entry}")
    print(f"{name}: {target} ({commit})")
    return target


if __name__ == "__main__":
    for source in SOURCES:
        setup(source)
