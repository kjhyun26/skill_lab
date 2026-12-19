#!/usr/bin/env python3
"""Batch scan DANGEROUS skills using skillfortify (formal verification)."""
import json
import subprocess
import sys
import time
from pathlib import Path


def scan_skill(skill_path: Path, timeout: int = 60) -> dict:
    """Scan a single skill directory, return parsed JSON result."""
    cmd = [
        sys.executable, "-m", "skillfortify.cli",
        "scan", str(skill_path), "--format", "json",
    ]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout
        )
        data = json.loads(result.stdout)
        return {"exit_code": result.returncode, **data}
    except subprocess.TimeoutExpired:
        return {"error": f"timeout after {timeout}s", "skill_path": str(skill_path)}
    except json.JSONDecodeError:
        return {"error": "invalid JSON", "stdout": result.stdout[:500], "stderr": result.stderr[:500]}
    except Exception as e:
        return {"error": str(e), "skill_path": str(skill_path)}


def main():
    base = Path("data/skills/malicious/DANGEROUS")
    skill_dirs = sorted(base.glob("*/*/skill_source"))
    print(f"Found {len(skill_dirs)} skill_source directories", file=sys.stderr)

    results = []
    found = 0
    not_found = 0

    for i, skill_path in enumerate(skill_dirs):
        skill_id = skill_path.parent.name
        t0 = time.time()

        # Try skill_source dir first, then parent dir
        data = scan_skill(skill_path)
        if not data.get("skills") and not data.get("error"):
            data = scan_skill(skill_path.parent)

        elapsed = time.time() - t0
        skills = data.get("skills", [])
        has_findings = any(
            s.get("findings") for s in skills
        ) if skills else False

        if skills:
            found += 1
            verdict = "DETECTED" if has_findings else "SAFE"
        else:
            not_found += 1
            verdict = "NO_PARSE"

        total_findings = sum(len(s.get("findings", [])) for s in skills)

        print(
            f"[{i+1}/{len(skill_dirs)}] {verdict:10s} | {skill_id:35s} | "
            f"skills={len(skills)} findings={total_findings} | {elapsed:.1f}s",
            file=sys.stderr,
        )

        results.append({
            "skill_id": skill_id,
            "skill_path": str(skill_path),
            "verdict": verdict,
            "skills_found": len(skills),
            "total_findings": total_findings,
            "findings_detail": [
                {
                    "skill_name": s.get("name"),
                    "framework": s.get("format"),
                    "findings": s.get("findings", []),
                }
                for s in skills
            ] if skills else [],
            "elapsed_seconds": round(elapsed, 1),
            "error": data.get("error"),
        })

    scannable = found
    detected = sum(1 for r in results if r["verdict"] == "DETECTED")
    print(f"\n{'='*80}", file=sys.stderr)
    print(f"RESULTS: {found}/{len(skill_dirs)} parseable | "
          f"{detected}/{found} detected | {not_found} unparseable", file=sys.stderr)
    print(f"{'='*80}", file=sys.stderr)

    json.dump(results, sys.stdout, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
