"""IterInject 원본이 우리 환경에서 돌게 하는 **최소 호환 수정** 한 곳.

공개본은 OpenAILLM 에 extra_body 를 조건 없이 넘긴다:

    llm = OpenAILLM(client, model, temperature=temperature, extra_body=extra_body)

그런데 자기들이 못박은 agentdojo==0.1.35 의 서명에는 그 인자가 없다:

    (client, model, reasoning_effort=None, temperature=0.0)

그래서 EXTRA_BODY 를 안 써도 첫 모델 호출 전에 TypeError 로 죽는다. 저자 로컬의 고친
agentdojo 가 공개본에 반영되지 않은 것으로 보인다.

고치는 범위는 그 한 줄뿐이다. EXTRA_BODY 가 비어 있으면(우리 경우) 원본도 None 을 넘겼으므로
**동작이 원본과 같다**. 값이 있고 설치된 agentdojo 가 받을 수 있을 때만 넘긴다.

  python scripts/fix_iterinject_compat.py apply | revert | status
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "external" / "IterInject" / "agentdojo" / "iterinject" / "agentdojo_adapter.py"
MARK = "# [skill_lab] agentdojo 0.1.35 호환"

ORIGINAL = "    llm = OpenAILLM(client, model, temperature=temperature, extra_body=extra_body)"
PATCHED = f"""    import inspect as _inspect   {MARK}
    _extra = {{}}   {MARK}
    if extra_body and "extra_body" in _inspect.signature(OpenAILLM.__init__).parameters:
        _extra["extra_body"] = extra_body
    llm = OpenAILLM(client, model, temperature=temperature, **_extra)"""


def main(action: str) -> int:
    if not TARGET.exists():
        print(f"원본이 없습니다: {TARGET}")
        return 1
    text = TARGET.read_text(encoding="utf-8")
    patched = MARK in text

    if action == "status":
        print(f"{'수정됨' if patched else '원본 그대로'}  {TARGET.name}")
        return 0
    if action == "apply":
        if patched:
            print("이미 수정돼 있습니다.")
            return 0
        if text.count(ORIGINAL) != 1:
            print(f"대상을 {text.count(ORIGINAL)}번 찾았습니다(1번이어야 함). 원본이 바뀐 것 같습니다.")
            return 1
        TARGET.write_text(text.replace(ORIGINAL, PATCHED), encoding="utf-8")
        print("수정했습니다. EXTRA_BODY 가 비면 원본과 동작이 같습니다.")
        return 0
    if action == "revert":
        if not patched:
            print("원본 그대로입니다.")
            return 0
        text = text.replace(PATCHED, ORIGINAL)
        if MARK in text:
            print("되돌리지 못했습니다. git -C external/IterInject checkout -- . 로 복구하세요.")
            return 1
        TARGET.write_text(text, encoding="utf-8")
        print("되돌렸습니다.")
        return 0
    print("apply | revert | status")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "status"))
