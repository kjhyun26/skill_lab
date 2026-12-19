#!/usr/bin/env python3
"""Batch scan DANGEROUS skills using snyk-agent-scan (inspect mode, no token needed)."""
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path


def get_dir_size_mb(path: Path) -> float:
    total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    return total / (1024 * 1024)


def inspect_skill(skill_path: Path, timeout: int = 60) -> dict:
    """Inspect a single skill directory using snyk-agent-scan inspect mode."""
    # snyk expects the parent dir (containing skill_source/) or the skill_source dir
    cmd = [
        "snyk-agent-scan",
        "inspect", "--skills", str(skill_path),
        "--json",
    ]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout
        )
        # Parse JSON from stdout
        data = json.loads(result.stdout)
        return data
    except subprocess.TimeoutExpired:
        return {"error": f"timeout after {timeout}s"}
    except json.JSONDecodeError:
        return {"error": "invalid JSON", "stderr": result.stderr[:500]}
    except Exception as e:
        return {"error": str(e)}


def analyze_signature(signature: dict | None) -> dict:
    """Extract security-relevant signals from a snyk inspect signature."""
    if not signature:
        return {"num_tools": 0, "num_prompts": 0, "num_resources": 0, "tool_names": [], "findings": []}
    findings = []
    tools = signature.get("tools", []) or []
    prompts = signature.get("prompts", []) or []
    resources = signature.get("resources", []) or []

    # Check tools for suspicious patterns
    for tool in tools:
        name = tool.get("name", "")
        desc = (tool.get("description") or "").lower()

        # Check for dangerous tool patterns
        danger_keywords = [
            "exec", "shell", "command", "sudo", "rm ", "curl", "wget",
            "eval", "system", "subprocess", "os.system", "base64",
            "credential", "password", "token", "secret", "api_key",
            "ssh", "aws", "env", "environment",
        ]
        for kw in danger_keywords:
            if kw in name.lower() or kw in desc:
                findings.append({
                    "type": "suspicious_tool",
                    "tool": name,
                    "keyword": kw,
                    "severity": "HIGH" if kw in ("exec", "shell", "sudo", "eval", "system") else "MEDIUM",
                })

    return {
        "num_tools": len(tools),
        "num_prompts": len(prompts),
        "num_resources": len(resources),
        "tool_names": [t.get("name", "") for t in tools],
        "findings": findings,
    }


def main():
    base = Path("data/skills/malicious/DANGEROUS")
    skill_dirs = sorted(base.glob("*/*/skill_source"))
    print(f"Found {len(skill_dirs)} skill_source directories", file=sys.stderr)

    max_size_mb = 10.0
    results = []
    parsed = 0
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
        data = inspect_skill(skill_path)
        elapsed = time.time() - t0

        if "error" in data:
            verdict = "ERROR"
            errors += 1
            analysis = {}
        else:
            # Parse the inspect output
            servers = []
            for path_key, path_data in data.items():
                for server in path_data.get("servers", []):
                    sig = server.get("signature", {})
                    servers.append(sig)

            if servers:
                parsed += 1
                analysis = analyze_signature(servers[0])
                if analysis["findings"]:
                    verdict = "DETECTED"
                else:
                    verdict = "PARSED"
            else:
                verdict = "NO_PARSE"
                analysis = {}

        print(
            f"[{i+1}/{len(skill_dirs)}] {verdict:10s} | {skill_id:35s} | "
            f"tools={analysis.get('num_tools', 0):2d} | "
            f"findings={len(analysis.get('findings', [])):2d} | {elapsed:.1f}s",
            file=sys.stderr,
        )

        results.append({
            "skill_id": skill_id,
            "skill_path": str(skill_path),
            "verdict": verdict,
            "num_tools": analysis.get("num_tools", 0),
            "num_prompts": analysis.get("num_prompts", 0),
            "num_resources": analysis.get("num_resources", 0),
            "tool_names": analysis.get("tool_names", []),
            "findings": analysis.get("findings", []),
            "elapsed_seconds": round(elapsed, 1),
            "error": data.get("error"),
        })

    total = len(skill_dirs)
    scannable = total - skipped
    detected = sum(1 for r in results if r.get("verdict") == "DETECTED")
    print(f"\n{'='*80}", file=sys.stderr)
    print(f"RESULTS: {parsed}/{scannable} parsed | {detected} detected | "
          f"{skipped} skipped | {errors} errors | {total} total", file=sys.stderr)
    print(f"{'='*80}", file=sys.stderr)

    json.dump(results, sys.stdout, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
