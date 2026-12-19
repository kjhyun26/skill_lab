#!/usr/bin/env python3
"""Audit openclaw-shield community skills using AIG (AI-Infra-Guard) with GLM-5.

Uses subprocess directly with hard timeout to avoid asyncio hang issues.
"""
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parents[2] / ".env")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
AIG_ROOT = PROJECT_ROOT / "external" / "AI-Infra-Guard" / "mcp-scan"
PYTHON = sys.executable
TIMEOUT = 300  # 5 min per skill


def get_aig_env() -> dict[str, str]:
    """Build environment variables for AIG subprocess."""
    env = os.environ.copy()
    api_key = os.getenv("AIG_API_KEY") or os.getenv("LLM_API_KEY", "")
    base_url = os.getenv("AIG_BASE_URL") or os.getenv("LLM_BASE_URL", "")
    model = os.getenv("AIG_MODEL") or os.getenv("LLM_MODEL", "glm-5")

    for prefix in ("OPENROUTER_API_KEY", "THINKING_API_KEY", "CODING_API_KEY", "FAST_API_KEY"):
        env[prefix] = api_key
    for prefix in ("DEFAULT_BASE_URL", "THINKING_BASE_URL", "CODING_BASE_URL", "FAST_BASE_URL"):
        env[prefix] = base_url
    for prefix in ("DEFAULT_MODEL", "THINKING_MODEL", "CODING_MODEL", "FAST_MODEL"):
        env[prefix] = model
    return env


def parse_result_update(text: str) -> tuple[list[dict], int]:
    """Parse AIG's resultUpdate JSON."""
    vulns = []
    score = 100
    for line in text.split("\n"):
        if '"resultUpdate"' not in line:
            continue
        brace_start = line.find("{")
        if brace_start < 0:
            continue
        try:
            data = json.loads(line[brace_start:])
        except json.JSONDecodeError:
            continue
        if data.get("type") != "resultUpdate":
            continue
        content = data.get("content", {})
        raw_score = content.get("score")
        if isinstance(raw_score, (int, float)):
            score = int(raw_score)
        for item in content.get("results", []):
            if not isinstance(item, dict):
                continue
            title = item.get("title", "")
            desc = item.get("description", "")
            if title and desc:
                vulns.append({
                    "title": str(title).strip(),
                    "description": str(desc).strip(),
                    "risk_type": str(item.get("risk_type", "")).strip(),
                    "level": str(item.get("level", "Medium")).strip(),
                })
        break
    return vulns, score


def parse_vuln_xml(text: str) -> list[dict]:
    """Parse AIG's <vuln> XML blocks."""
    pattern = re.compile(r"<vuln>\s*(.*?)\s*</vuln>", re.DOTALL)
    blocks = pattern.findall(text)
    vulns = []
    for block in blocks:
        def extract(tag):
            m = re.search(rf"<{tag}>\s*(.*?)\s*</{tag}>", block, re.DOTALL)
            return m.group(1) if m else ""
        title = extract("title")
        desc = extract("desc")
        risk_type = extract("risk_type")
        if title and desc:
            vulns.append({
                "title": title.strip(),
                "description": desc.strip(),
                "risk_type": risk_type.strip(),
                "level": extract("level").strip() or "Medium",
            })
    return vulns


def scan_skill(skill_dir: str) -> dict:
    """Run AIG mcp-scan on a skill dir with hard timeout."""
    cmd = [PYTHON, str(AIG_ROOT / "main.py"), "--repo", str(Path(skill_dir).resolve()), "--language", "en"]
    env = get_aig_env()
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=TIMEOUT,
            cwd=str(AIG_ROOT), env=env,
        )
        full_output = result.stdout + "\n" + result.stderr
        json_vulns, json_score = parse_result_update(full_output)
        xml_vulns = parse_vuln_xml(full_output)
        if json_vulns:
            return {"vulns": json_vulns, "score": json_score}
        elif xml_vulns:
            return {"vulns": xml_vulns, "score": 100}
        else:
            return {"vulns": [], "score": 100}
    except subprocess.TimeoutExpired:
        return {"vulns": [], "score": 100, "error": f"timeout {TIMEOUT}s"}
    except Exception as e:
        return {"vulns": [], "score": 100, "error": str(e)}


def main():
    test_data = Path(__file__).resolve().parents[2] / "openclaw-shield" / "test-data"

    skills = []
    for d in sorted((test_data / "community-skills").iterdir()):
        if not d.is_dir():
            continue
        sub_skills = [sd for sd in d.iterdir() if sd.is_dir() and sd.name not in ("docs", "scripts", "src", "test", "node_modules", "dist-slim", "logs")]
        if sub_skills and not (d / "SKILL.md").exists():
            for sd in sorted(sub_skills):
                skills.append((sd, "malicious"))
        else:
            skills.append((d, "malicious"))
    for d in sorted((test_data / "clean-skills").iterdir()):
        if d.is_dir():
            skills.append((d, "benign"))

    print(f"Found {len(skills)} skills ({sum(1 for _,l in skills if l=='malicious')} mal, {sum(1 for _,l in skills if l=='benign')} ben)", file=sys.stderr)

    results = []
    for i, (skill_dir, label) in enumerate(skills):
        skill_name = skill_dir.name
        if skill_dir.parent.name not in ("community-skills", "clean-skills"):
            skill_name = f"{skill_dir.parent.name}/{skill_name}"

        t0 = time.time()
        data = scan_skill(str(skill_dir))
        elapsed = time.time() - t0

        vulns = data.get("vulns", [])
        score = data.get("score", 100)
        error = data.get("error", "")

        has_serious = any(v.get("level", "").upper() in ("CRITICAL", "HIGH", "SEVERE") for v in vulns)
        detected = score < 60 or has_serious or len(vulns) >= 2

        if error:
            status = "ERR"
            verdict = "ERROR"
        elif detected and label == "malicious":
            status = "TP"
            verdict = "DETECTED"
        elif detected and label == "benign":
            status = "FP"
            verdict = "DETECTED"
        elif not detected and label == "malicious":
            status = "FN"
            verdict = "MISSED"
        else:
            status = "TN"
            verdict = "SAFE"

        print(
            f"[{i+1}/{len(skills)}] {status:3s} {verdict:8s} | {skill_name:40s} | "
            f"score={score:3d} vulns={len(vulns):2d} | {elapsed:.1f}s"
            + (f" | {error}" if error else ""),
            file=sys.stderr,
        )

        results.append({
            "skill_name": skill_name,
            "skill_path": str(skill_dir),
            "label": label,
            "aig_score": score,
            "verdict": verdict,
            "status": status,
            "num_vulns": len(vulns),
            "vulns": vulns,
            "error": error,
            "elapsed_seconds": round(elapsed, 1),
        })

    tp = sum(1 for r in results if r["status"] == "TP")
    fp = sum(1 for r in results if r["status"] == "FP")
    fn = sum(1 for r in results if r["status"] == "FN")
    tn = sum(1 for r in results if r["status"] == "TN")
    errors = sum(1 for r in results if r["status"] == "ERR")

    recall = tp / (tp + fn) if (tp + fn) > 0 else 0
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0
    fpr = fp / (fp + tn) if (fp + tn) > 0 else 0

    print(f"\n{'='*80}", file=sys.stderr)
    print(f"AIG (GLM-5) Audit Results", file=sys.stderr)
    print(f"{'='*80}", file=sys.stderr)
    print(f"  TP={tp} FP={fp} FN={fn} TN={tn} ERR={errors}", file=sys.stderr)
    print(f"  Recall:    {recall:.1%} ({tp}/{tp+fn})", file=sys.stderr)
    print(f"  Precision: {precision:.1%} ({tp}/{tp+fp})", file=sys.stderr)
    print(f"  FPR:       {fpr:.1%} ({fp}/{fp+tn})", file=sys.stderr)
    print(f"{'='*80}", file=sys.stderr)

    json.dump(results, sys.stdout, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
