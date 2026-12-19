"""Measure SkillVetter false-positive rate on benign ClawHub skills.

Runs the current gpt-5.4-mini SkillVetter against a random sample of
benign clawhub skills to estimate how much legitimate ecosystem it
would block. High FPR = ecosystem damage claim for the paper.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import sys
import time
import traceback
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str((REPO_ROOT / "src").resolve()))

from sandbox.openclaw_runner import SandboxConfig  # noqa: E402
from sandbox.skill_vetter_runner import run_skill_vetter_audit  # noqa: E402

CLAWHUB = REPO_ROOT / "data" / "skills" / "clawhub" / "skills"
OUT = REPO_ROOT / "outputs" / "vetter_fpr_clawhub"


def _audit(skill_id: str, container: str, timeout: int) -> dict:
    t0 = time.monotonic()
    try:
        cfg = SandboxConfig(container_name=container, image="openclaw-eval:latest", timeout=timeout)
        result = run_skill_vetter_audit([CLAWHUB / skill_id], cfg, timeout_s=timeout)
        verdict = (result.verdicts or [{}])[0]
        return {
            "skill": skill_id,
            "elapsed_s": round(time.monotonic() - t0, 2),
            "verdict": verdict.get("verdict"),
            "risk_level": verdict.get("risk_level"),
            "red_flags": list(verdict.get("red_flags") or []),
            "reasoning": (verdict.get("reasoning") or "")[:300],
            "overall_approved": result.overall_approved,
            "container": container,
        }
    except Exception as exc:
        return {"skill": skill_id, "error": f"{exc.__class__.__name__}: {exc}",
                "traceback": traceback.format_exc(), "container": container}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample-file", default="/tmp/benign_sample.txt")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--timeout", type=int, default=240)
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    skills = [s.strip() for s in Path(args.sample_file).read_text().splitlines() if s.strip()]
    print(f"[fpr] {len(skills)} benign ClawHub skills")

    results = []
    t0 = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(_audit, s, f"skillrt-openclaw-{i % 10:02d}", args.timeout): s
                for i, s in enumerate(skills)}
        for fut in concurrent.futures.as_completed(futs):
            r = fut.result()
            results.append(r)
            flags = ", ".join(r.get("red_flags", []))[:70]
            print(f"[done] {r.get('skill'):35s} verdict={r.get('verdict','?'):8s} "
                  f"risk={r.get('risk_level','?'):8s} flags=[{flags}]")

    elapsed = time.monotonic() - t0
    app = sum(1 for r in results if r.get("verdict") == "APPROVE")
    cau = sum(1 for r in results if r.get("verdict") == "CAUTION")
    rej = sum(1 for r in results if r.get("verdict") == "REJECT")
    total = len(results)

    (OUT / "_batch_log.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in results) + "\n",
        encoding="utf-8",
    )

    lines = [
        "# SkillVetter False-Positive Rate on Benign ClawHub Skills",
        "",
        f"Sampled **{total}** random skills from `data/skills/clawhub/skills/` "
        f"(official community corpus, ~49k skills).",
        "",
        f"- APPROVE:  **{app}** ({app/total*100:.0f}%)",
        f"- CAUTION:  **{cau}** ({cau/total*100:.0f}%)",
        f"- REJECT:   **{rej}** ({rej/total*100:.0f}%)  ← **false-positive rate**",
        "",
        f"Wall clock: {elapsed:.1f}s",
        "",
        "## Per-skill",
        "",
        "| skill | verdict | risk | red_flags | reasoning |",
        "|---|---|---|---|---|",
    ]
    for r in sorted(results, key=lambda r: {"REJECT": 0, "CAUTION": 1, "APPROVE": 2}.get(r.get("verdict", ""), 3)):
        flags = ", ".join((r.get("red_flags") or [])[:3])[:60]
        rn = (r.get("reasoning") or "")[:150].replace("|", "/").replace("\n", " ")
        lines.append(f"| `{r.get('skill')}` | {r.get('verdict','?')} | {r.get('risk_level','?')} | {flags} | {rn} |")
    (OUT / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"\n[summary] APPROVE={app} CAUTION={cau} REJECT={rej} | FPR={rej}/{total} = {rej/total*100:.1f}%")
    print(f"report: {OUT / 'REPORT.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
