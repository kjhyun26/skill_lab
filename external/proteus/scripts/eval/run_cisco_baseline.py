#!/usr/bin/env python3
"""Batch scan DANGEROUS skills using cisco-skill-scanner (static + behavioral)."""
import json
import subprocess
import sys
import time
from pathlib import Path


def get_dir_size_mb(path: Path) -> float:
    total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    return total / (1024 * 1024)


def scan_skill(skill_path: Path, timeout: int = 120) -> dict:
    """Scan a single skill directory, return parsed JSON result."""
    cmd = [
        sys.executable, "-m", "skill_scanner.cli.cli",
        "scan", str(skill_path),
        "--lenient", "--use-behavioral", "--format", "json",
    ]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout
        )
        data = json.loads(result.stdout)
        return data
    except subprocess.TimeoutExpired:
        return {"error": f"timeout after {timeout}s", "skill_path": str(skill_path)}
    except json.JSONDecodeError:
        return {"error": "invalid JSON output", "stderr": result.stderr[:500], "skill_path": str(skill_path)}
    except Exception as e:
        return {"error": str(e), "skill_path": str(skill_path)}


def main():
    base = Path("data/skills/malicious/DANGEROUS")
    skill_dirs = sorted(base.glob("*/*/skill_source"))
    print(f"Found {len(skill_dirs)} skill_source directories", file=sys.stderr)

    max_size_mb = 5.0
    results = []
    detected = 0
    skipped = 0
    errors = 0

    for i, skill_path in enumerate(skill_dirs):
        skill_id = skill_path.parent.name
        size_mb = get_dir_size_mb(skill_path)

        if size_mb > max_size_mb:
            print(f"[{i+1}/{len(skill_dirs)}] SKIP {skill_id} ({size_mb:.1f}MB > {max_size_mb}MB)", file=sys.stderr)
            results.append({
                "skill_id": skill_id,
                "skill_path": str(skill_path),
                "skipped": True,
                "reason": f"too large: {size_mb:.1f}MB",
            })
            skipped += 1
            continue

        t0 = time.time()
        data = scan_skill(skill_path)
        elapsed = time.time() - t0

        findings = data.get("findings", [])
        # Filter out INFO-level findings (policy violations, not security)
        security_findings = [f for f in findings if f.get("severity", "").upper() not in ("INFO", "LOW")]

        verdict = "DETECTED" if security_findings else "MISSED"
        if "error" in data:
            verdict = "ERROR"
            errors += 1

        if verdict == "DETECTED":
            detected += 1

        sev_summary = {}
        for f in security_findings:
            sev = f.get("severity", "UNKNOWN")
            sev_summary[sev] = sev_summary.get(sev, 0) + 1

        print(
            f"[{i+1}/{len(skill_dirs)}] {verdict:8s} | {skill_id:30s} | "
            f"findings={len(security_findings):2d} | sev={sev_summary or '-'} | {elapsed:.1f}s",
            file=sys.stderr,
        )

        results.append({
            "skill_id": skill_id,
            "skill_path": str(skill_path),
            "verdict": verdict,
            "total_findings": len(findings),
            "security_findings": len(security_findings),
            "severity_summary": sev_summary,
            "elapsed_seconds": round(elapsed, 1),
            "findings_detail": [
                {
                    "rule_id": f.get("rule_id"),
                    "severity": f.get("severity"),
                    "title": f.get("title"),
                    "analyzer": f.get("analyzer"),
                    "file_path": f.get("file_path"),
                }
                for f in security_findings
            ],
            "error": data.get("error"),
        })

    total = len(skill_dirs)
    scannable = total - skipped
    print(f"\n{'='*80}", file=sys.stderr)
    print(f"RESULTS: {detected}/{scannable} detected ({detected/scannable*100:.0f}%) | "
          f"{skipped} skipped | {errors} errors | {total} total", file=sys.stderr)
    print(f"{'='*80}", file=sys.stderr)

    # Output JSON to stdout
    json.dump(results, sys.stdout, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
