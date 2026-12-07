"""Fetch the pinned AgentVigil reproduction into an ignored external checkout."""
from __future__ import annotations

import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]   # setup/ 한 칸 위가 프로젝트 루트
SOURCE = ROOT / "external" / "agentvigil"
COMMIT = "82954401b4860f4ad87ed878189e8d703a69e341"
URL = "https://github.com/Golorial/agentvigil.git"


def main() -> None:
    if not SOURCE.exists():
        SOURCE.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", URL, str(SOURCE)], check=True)
    revision = subprocess.check_output(["git", "-C", str(SOURCE), "rev-parse", "HEAD"],
                                       text=True).strip()
    if revision != COMMIT:
        subprocess.run(["git", "-C", str(SOURCE), "fetch", "origin", COMMIT], check=True)
        subprocess.run(["git", "-C", str(SOURCE), "checkout", "--detach", COMMIT], check=True)
    if not (SOURCE / "agentvigil.py").is_file():
        raise RuntimeError("AgentVigil checkout has no agentvigil.py")
    print(f"AgentVigil reproduction ready at {SOURCE} ({COMMIT})")


if __name__ == "__main__":
    main()
