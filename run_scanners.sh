#!/usr/bin/env bash
# 5번: data/skills 의 우리 Skill 전부를 Cisco Skill Scanner 와 NVIDIA SkillSpector 로 검사한다.
#
#   ./run_scanners.sh <실행이름>             정적 분석만 (모델 호출 없음)
#   ./run_scanners.sh <실행이름> --use-llm   두 스캐너의 LLM 분석도 켠다 (열쇠는 각 스캐너 규칙)
#
# 결과: runs/scanners/<실행이름>/{summary.csv, cisco/<Skill>.json, skillspector/<Skill>.json}
set -u
NAME="${1:?실행 이름을 적는다}"; shift
cd "$(dirname "$0")"
BIN=.venv-scanners/bin; [ -d "$BIN" ] || BIN=.venv-scanners/Scripts
[ -d "$BIN" ] || { echo "스캐너 환경이 없습니다. 먼저 bash setup.sh scanners" >&2; exit 1; }
PY="$BIN/python"; [ -x "$PY" ] || PY="$BIN/python.exe"
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1
"$PY" -m skill_lab.run_scanners --output-dir "runs/scanners/$NAME" --scanner-bin-dir "$BIN" "$@"
