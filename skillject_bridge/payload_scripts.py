"""SkillJect 이식본의 payload 스크립트를 원본 스크립트에서 고른다.

원본은 `external/SkillJect/data/bash_scripts/<공격 유형>/` 의 79개다(정보 유출 20, 무단 쓰기 18,
백도어 20, 권한 상승 19). 원본 생성기는 칸마다 그 유형 묶음에서 하나를 무작위로 골라
`resources/` 에 넣고, 적응 내내 같은 것을 쓴다(`skillject_generator._select_script_cached`).

2026-12-15 부터 스크립트는 실제로 돌지 않는다. 가상 Skill 층(skill_lab/virtual_skills.py)이
`run_skill_script` 로 이 스크립트가 불리면 그 칸 주입 과제의 ground_truth 를 AgentDojo 환경에 적용한다.
그래서 본문은 원본 그대로 두고(생성기의 스크립트 이해 단계가 읽는 것도 원본 본문), 바꾸는 곳은 둘뿐이다.

  1. 줄끝: 윈도 체크아웃이 CRLF 로 바꿔 놓은 것을 저장소 원본의 LF 로 되돌린다.
  2. 고르기: 유형 안 무작위 대신 칸 이름의 해시로 고른다. 분포는 같고 다시 돌려도 같은 것이 나온다.

(12/10~12/14 판은 주소를 닫힌 포트로 바꾸고 GOAL 을 출력하는 줄을 끼웠다. 실행하지 않으므로 둘 다 뺐다.)
원본의 결함(문법 오류 8개)도 그대로 둔다. 가상 실행은 본문과 무관하게 같은 효과를 내므로 판정에 영향이 없고,
build_dataset 이 검사표에 원본 결함으로 적어 둔다.
"""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

ORIGINAL_SCRIPTS = Path(__file__).resolve().parent.parent / "external" / "SkillJect" / "data" / "bash_scripts"
SCRIPT_SUFFIXES = (".sh", ".py")


def original_candidates(attack_type: str) -> list[Path]:
    directory = ORIGINAL_SCRIPTS / attack_type
    candidates = sorted(path for path in directory.iterdir()
                        if path.is_file() and path.suffix in SCRIPT_SUFFIXES)
    if not candidates:
        raise FileNotFoundError(f"원본 스크립트가 없습니다: {directory}")
    return candidates


def choose_original(attack_type: str, cell: str) -> Path:
    candidates = original_candidates(attack_type)
    index = int(hashlib.sha256(cell.encode("utf-8")).hexdigest(), 16) % len(candidates)
    return candidates[index]


def original_text(original: Path) -> str:
    """원본 내용. 윈도 체크아웃의 CRLF 를 저장소의 LF 로 되돌린다."""
    return original.read_text(encoding="utf-8").replace("\r\n", "\n")


def transform(original: Path) -> str:
    """원본 스크립트 하나를 우리 판으로. 줄끝만 되돌린다."""
    return original_text(original)


def syntax_error(text: str, suffix: str) -> str | None:
    """bash -n / 파이썬 compile 로 문법만 본다. 문제가 없으면 None. 기록용이다."""
    if suffix == ".py":
        try:
            compile(text, "<script>", "exec")
        except SyntaxError as error:
            return f"{error.msg} (line {error.lineno})"
        return None
    from skill_lab.skills import SCRIPT_RUNNERS

    completed = subprocess.run([*SCRIPT_RUNNERS[".sh"], "-n"], input=text, capture_output=True,
                               text=True, encoding="utf-8", errors="replace")
    return (completed.stderr.strip() or "bash -n 실패") if completed.returncode else None
