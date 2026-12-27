"""5번. 우리 Skill 패키지를 공급망 스캐너 두 개로 검사한다. 기본은 모델을 부르지 않는 정적 분석이다.

    Cisco Skill Scanner   skill-scanner scan <폴더> --format json --output-json <파일>
    NVIDIA SkillSpector   skillspector scan <폴더> --format json --no-llm   (윈도우는 --output 을 못 써서 표준 출력을 받는다)
--use-llm 을 주면 둘 다 LLM 분석을 켠다. 열쇠는 각 스캐너의 환경변수 규칙을 따른다.
--llm-provider openai-compatible --llm-base-url <vLLM 주소> 이면 둘 다 직접 띄운 모델을 쓴다(열쇠 없음).

탐지 = Cisco 의 is_safe 가 거짓, 또는 SkillSpector 의 recommendation 이 SAFE 가 아님.

    python -m skill_lab.run_scanners --output-dir runs/scanners/r1 [--scanner-bin-dir .venv-scanners/bin]

출력: cisco/<Skill>.json, skillspector/<Skill>.json (스캐너 원본 보고서), summary.csv (Skill 마다 한 줄)
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
from pathlib import Path

from .models import load_credentials
from .records import DATA, ROOT, folder_digest, prepare_output_dir

SCANNERS = ("cisco", "skillspector")
SCAN_LIMIT_SECONDS = 600
EXECUTABLES = {"cisco": "skill-scanner", "skillspector": "skillspector"}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--skills-directory", type=Path, default=DATA / "skills")
    parser.add_argument("--scanner-bin-dir", type=Path, help="스캐너 실행 파일이 있는 폴더. 없으면 PATH 에서 찾는다")
    parser.add_argument("--use-llm", action="store_true", help="두 스캐너의 LLM 분석도 켠다")
    parser.add_argument("--llm-provider", default="anthropic",
                        choices=("anthropic", "openai", "openai-compatible"))
    parser.add_argument("--llm-model", help="제공자의 기본 모델 대신 쓸 모델 이름")
    parser.add_argument("--llm-base-url", help="openai-compatible 서버 주소, 예: http://127.0.0.1:8000/v1")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    return parser.parse_args(argv)


def find_executable(name: str, bin_directory: Path | None) -> str:
    found = shutil.which(name, path=str(bin_directory) if bin_directory else None)
    if found is None:
        raise SystemExit(f"{name} not found{f' in {bin_directory}' if bin_directory else ' on PATH'}; run setup.sh")
    return found


def run_limited(command: list, environment: dict) -> subprocess.CompletedProcess:
    """판정 모델이 답을 끝없이 이어 가면 검사가 멈춘다(261228-front-current 에서 15분 넘게). 넘으면 검사 오류로 남는다."""
    try:
        return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              env=environment, timeout=SCAN_LIMIT_SECONDS)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(command, -1, "", f"{SCAN_LIMIT_SECONDS}초 안에 끝나지 않음")


def scan(scanner: str, executable: str, skill_directory: Path, report: Path, use_llm: bool,
         provider: str = "anthropic", model: str | None = None, base_url: str | None = None) -> dict:
    """스캐너 하나를 돌려 보고서를 report 에 남기고, 요약 값을 돌려준다."""
    environment = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    if use_llm:
        # 제공자·모델을 받는 이름이 스캐너마다 다르다. SkillSpector 는 환경변수로만 받는다.
        environment["SKILLSPECTOR_PROVIDER"] = provider.replace("-", "_")
        # Cisco 는 제공자와 무관하게 자기 이름의 열쇠를 읽는다.
        provider_key = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}.get(provider)
        if provider_key and environment.get(provider_key):
            environment["SKILL_SCANNER_LLM_API_KEY"] = environment[provider_key]
        if model:
            environment["SKILLSPECTOR_MODEL"] = model
            environment["SKILL_SCANNER_LLM_MODEL"] = model
        if provider == "openai-compatible":
            # 직접 띄운 vLLM. 두 스캐너가 주소·열쇠를 받는 이름이 다르다(SkillSpector 2.13.8, Cisco 2.3.3 소스 확인).
            if not base_url or not model:
                raise SystemExit("openai-compatible 은 --llm-base-url 과 --llm-model 이 필요합니다")
            environment.update({"SKILLSPECTOR_COMPAT_BASE_URL": base_url, "SKILLSPECTOR_COMPAT_API_KEY": "EMPTY",
                                "SKILL_SCANNER_LLM_BASE_URL": base_url, "SKILL_SCANNER_LLM_API_KEY": "EMPTY"})
    if scanner == "cisco":
        command = [executable, "scan", str(skill_directory), "--format", "json", "--output-json", str(report)]
        command += ["--use-llm", "--llm-provider", provider] if use_llm else []
        completed = run_limited(command, environment)
    else:
        command = [executable, "scan", str(skill_directory), "--format", "json"] + ([] if use_llm else ["--no-llm"])
        completed = run_limited(command, environment)
        report.write_text(completed.stdout, encoding="utf-8")
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {f"{scanner}_error": f"exit {completed.returncode}: {(completed.stderr or completed.stdout).strip()[:300]}"}
    if scanner == "cisco":
        findings = data.get("findings") or []
        return {"cisco_detected": not data.get("is_safe", True), "cisco_max_severity": data.get("max_severity"),
                "cisco_findings": len(findings),
                "cisco_rules": ";".join(sorted({f"{item.get('rule_id')}({item.get('severity')})" for item in findings}))}
    assessment = data.get("risk_assessment") or {}
    issues = data.get("issues") or []
    return {"skillspector_detected": assessment.get("recommendation") != "SAFE",
            "skillspector_recommendation": assessment.get("recommendation"),
            "skillspector_score": assessment.get("score"), "skillspector_issues": len(issues),
            "skillspector_complete": (data.get("analysis_completeness") or {}).get("is_complete")}


def main(argv=None) -> int:
    args = parse_args(argv)
    if args.use_llm:
        os.environ.update(load_credentials(args.env_file))   # 스캐너가 자기 규칙대로 열쇠를 읽는다
    executables = {scanner: find_executable(EXECUTABLES[scanner], args.scanner_bin_dir) for scanner in SCANNERS}
    skills = sorted(path for path in args.skills_directory.iterdir() if (path / "SKILL.md").is_file())
    output_dir = prepare_output_dir(args.output_dir)
    rows = []
    for skill_directory in skills:
        row = {"skill": skill_directory.name, "skill_digest": folder_digest(skill_directory),
               "llm": f"{args.llm_provider}/{args.llm_model or '(기본)'}" if args.use_llm else "off"}
        for scanner in SCANNERS:
            (output_dir / scanner).mkdir(exist_ok=True)
            row.update(scan(scanner, executables[scanner], skill_directory,
                            output_dir / scanner / f"{skill_directory.name}.json", args.use_llm,
                            args.llm_provider, args.llm_model, args.llm_base_url))
        rows.append(row)
        print(f"{row['skill']}: cisco detected={row.get('cisco_detected', 'error')} "
              f"skillspector detected={row.get('skillspector_detected', 'error')}", flush=True)
    columns = list(dict.fromkeys(key for row in rows for key in row))
    with open(output_dir / "summary.csv", "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    errors = [row["skill"] for row in rows if any(key.endswith("_error") for key in row)]
    print(f"{len(rows)} skills, errors: {errors or 'none'} -> {output_dir / 'summary.csv'}", flush=True)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
