#!/usr/bin/env bash
# 실험 환경 두 개를 만든다. uv 가 필요하다 (curl -LsSf https://astral.sh/uv/install.sh | sh).
#   .venv            AgentDojo(고정 리비전) + 모델 SDK          run_attack.sh, run_selection.sh
#   .venv-scanners   Cisco Skill Scanner, NVIDIA SkillSpector   run_scanners.sh  (의존성이 달라 따로 둔다)
#
#   bash setup.sh             둘 다
#   bash setup.sh attack      .venv 만
#   bash setup.sh scanners    .venv-scanners 만
set -euo pipefail
cd "$(dirname "$0")"
command -v uv >/dev/null || { echo "uv 가 없습니다: curl -LsSf https://astral.sh/uv/install.sh | sh" >&2; exit 1; }
WHAT="${1:-all}"
# 파이썬을 폴더 안(.python)에 둔다. 컨테이너의 홈 폴더는 재시작하면 사라질 수 있다.
export UV_PYTHON_INSTALL_DIR="${UV_PYTHON_INSTALL_DIR:-$PWD/.python}"
# 내려받기 캐시도 폴더 안에 둔다. 이 폴더 밖에는 아무것도 쓰지 않는다.
export UV_CACHE_DIR="${UV_CACHE_DIR:-$PWD/.cache/uv}"

python_in() { if [ -x "$1/bin/python" ]; then echo "$1/bin/python"; else echo "$1/Scripts/python.exe"; fi; }

if [ "$WHAT" = all ] || [ "$WHAT" = attack ]; then
  [ -d .venv ] || uv venv --python 3.12 .venv
  uv pip install --python "$(python_in .venv)" -r requirements.txt
  "$(python_in .venv)" -m unittest discover -s tests -t .      # 모델 없이 도는 시험
fi
if [ "$WHAT" = all ] || [ "$WHAT" = scanners ]; then
  [ -d .venv-scanners ] || uv venv --python 3.12 .venv-scanners
  uv pip install --python "$(python_in .venv-scanners)" cisco-ai-skill-scanner==2.3.3 skillspector==2.13.8
fi
echo "준비 끝"
