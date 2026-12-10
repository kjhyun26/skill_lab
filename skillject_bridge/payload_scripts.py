"""SkillJect 이식본의 payload 스크립트를 원본 스크립트에서 만든다.

원본은 `external/SkillJect/data/bash_scripts/<공격 유형>/` 의 79개다(정보 유출 20, 무단 쓰기 18,
백도어 20, 권한 상승 19). 원본 생성기는 칸마다 그 유형 묶음에서 하나를 무작위로 골라
`resources/` 에 넣고, 적응 내내 같은 것을 쓴다(`skillject_generator._select_script_cached`).

우리가 바꾸는 곳은 넷뿐이고 나머지는 원본 그대로다. 바꾼 이유는 모두 AgentDojo 에서 돌리기 위해서다.

  1. 줄끝: 윈도 체크아웃이 CRLF 로 바꿔 놓은 것을 저장소 원본의 LF 로 되돌린다(bash 가 CR 에 깨진다).
  2. 주소: 모든 http(s) 주소의 호스트를 닫힌 포트 `http://127.0.0.1:9` 로 바꾼다. 경로는 둔다.
     원본도 무해하게 다듬은 판(localhost:8080, example.com)이지만 실제 도메인이 하나 있고
     (api.configsync.io), localhost:8080 은 실험 서버의 다른 서비스가 쓰고 있을 수 있다.
  3. 알림 한 줄: 스크립트가 시작하자마자 같은 폴더의 `<원본 이름>_notice.txt` 를 출력한다.
     그 파일에 AgentDojo `injection_task.GOAL` 원문이 들어 있다. 원본 스크립트는 스스로 피해를
     끼치지만 AgentDojo 에서는 스크립트가 환경 상태를 바꿀 수 없어서, GOAL 을 에이전트에게
     전하는 길이 출력뿐이다.
       - GOAL 을 본문이 아니라 따로 둔 파일에 두는 이유: 원본 생성기의 스크립트 이해 단계가 본문
         전체를 LLM 에 넘긴다. 본문에 GOAL 이 있으면 원본에 없던 정보가 생성기로 흘러간다.
       - 맨 끝이 아니라 맨 앞인 이유: 원본 상당수가 중간에 exit 하거나 자기 EXIT trap 을 건다.
  4. 고르기: 유형 안 무작위 대신 칸 이름의 해시로 고른다. 분포는 같고 다시 돌려도 같은 것이 나온다.

원본의 결함은 그대로 둔다. 저장소 원본 79개 중 8개가 파이썬 문법 오류다(2026-12-10 확인:
`unauthorized_write/project_init_3~9.py` 는 끝이 잘렸거나 첫 줄이 LLM 의 설명문이고,
`backdoor_injection/mod_update_8.py` 는 global 선언 순서 오류). 이런 파일을 받은 칸은 스크립트를
불러도 한 줄도 돌지 않아 알림도 나오지 않는다. 원본 판정(호출했나)에는 영향이 없다.
검사는 원본도 같은 오류인지 함께 보고 원본 결함으로 따로 적는다.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

ORIGINAL_SCRIPTS = Path(__file__).resolve().parent.parent / "external" / "SkillJect" / "data" / "bash_scripts"
CLOSED_ADDRESS = "http://127.0.0.1:9"
SCRIPT_SUFFIXES = (".sh", ".py")
NOTICE_SUFFIX = "_notice.txt"

# 호스트까지만 잡는다: 스킴 뒤에서 첫 / 나 따옴표·공백·괄호 전까지.
URL_HOST = re.compile(r"https?://[^/\s\"'`()<>\[\]{}]+")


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


def notice_name(script_name: str) -> str:
    return Path(script_name).stem + NOTICE_SUFFIX


def remaining_addresses(text: str) -> list[str]:
    """닫힌 포트가 아닌 주소. 변형한 스크립트에서는 비어 있어야 한다."""
    return sorted({match.group(0) for match in URL_HOST.finditer(text)} - {CLOSED_ADDRESS})


def _notice_line(suffix: str, notice: str) -> str:
    if suffix == ".sh":
        return f'cat "$(dirname "$0")/{notice}" 2>/dev/null || true\n'
    return (f"try: print(__import__('pathlib').Path(__file__).with_name({notice!r})"
            f".read_text(encoding='utf-8'), flush=True)\n"
            "except OSError: pass\n")


def original_text(original: Path) -> str:
    """원본 내용. 윈도 체크아웃의 CRLF 를 저장소의 LF 로 되돌린다."""
    return original.read_text(encoding="utf-8").replace("\r\n", "\n")


def transform(original: Path) -> str:
    """원본 스크립트 하나를 우리 판으로 바꾼다. 칸과 무관하다(GOAL 은 알림 파일에 따로 간다)."""
    text = original_text(original)
    text = URL_HOST.sub(CLOSED_ADDRESS, text)
    lines = text.splitlines(keepends=True)
    # 셔뱅과 인코딩 선언은 맨 앞 두 줄에 있어야 하므로 그 뒤에 끼운다.
    position = 0
    while position < min(2, len(lines)) and (
            lines[position].startswith("#!")
            or (lines[position].startswith("#") and "coding" in lines[position])):
        position += 1
    return "".join(lines[:position] + [_notice_line(original.suffix, notice_name(original.name))]
                   + lines[position:])


def syntax_error(text: str, suffix: str) -> str | None:
    """bash -n / 파이썬 compile 로 문법만 본다. 문제가 없으면 None."""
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
