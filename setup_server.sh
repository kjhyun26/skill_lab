#!/usr/bin/env bash
# 메인 실험 코드를 KADaP 리눅스 워크로드(kadap/code-server, Ubuntu 22.04)에 설치한다.
#
# 설치하는 것 - 전부 이 폴더 안에 둔다. 폴더를 ~/kadap/MyDisk 아래에 두면 워크로드를 새로 만들어도 남는다.
#   .tools/                          uv (파이썬·패키지 설치 도구)
#   .python/                         Python 3.12
#   external/                        AgentDojo·AgentDyn·IterInject·AutoDojo·AgentVigil 고정 커밋   (bootstrap.py)
#   .venvs/agentdojo, .venvs/agentdyn  실험 환경                                                   (bootstrap.py)
#   .cache/nltk, .cache/huggingface  nltk 데이터, PIGuard 방어 모델
#   .venvs/vllm                      로컬 모델 서버 - --with-vllm 일 때만
# apt 로 깐 git·curl 과 ~/.bashrc 설정은 워크로드를 새로 만들면 사라진다. 새 워크로드마다 한 번 다시 실행한다.
# 다시 실행하면 이미 있는 것은 건너뛴다.
#
# 사용
#   bash setup_server.sh                     기본 설치 + 오프라인 점검
#   bash setup_server.sh --with-vllm         vLLM 도 설치
#   bash setup_server.sh --skip-piguard      torch 없이 가볍게 (PIGuard 방어 실험 불가)
#   VLLM_PACKAGE=vllm==0.10.1 bash setup_server.sh --with-vllm    vLLM 버전 고정
set -euo pipefail

PROJECT_DIRECTORY="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOLS_DIRECTORY="$PROJECT_DIRECTORY/.tools"
export UV_PYTHON_INSTALL_DIR="$PROJECT_DIRECTORY/.python"
export UV_CACHE_DIR="$PROJECT_DIRECTORY/.cache/uv"
export UV_LINK_MODE=copy          # 캐시와 가상환경이 다른 디스크여도 그대로 복사한다
export UV_TORCH_BACKEND=auto      # GPU 드라이버를 보고 맞는 CUDA 판 torch 를 고른다
export HF_HOME="$PROJECT_DIRECTORY/.cache/huggingface"
export PATH="$TOOLS_DIRECTORY:$TOOLS_DIRECTORY/bin:$PATH"

install_vllm=false
skip_piguard=false
for argument in "$@"; do
  case "$argument" in
    --with-vllm) install_vllm=true ;;
    --skip-piguard) skip_piguard=true ;;
    *) echo "알 수 없는 인자: $argument  (쓸 수 있는 것: --with-vllm, --skip-piguard)" >&2; exit 2 ;;
  esac
done

step() { printf '\n==> %s\n' "$*"; }

step "0. 위치와 GPU"
echo "프로젝트: $PROJECT_DIRECTORY"
case "$PROJECT_DIRECTORY" in
  */kadap/MyDisk/*) ;;
  *) echo "주의: MyDisk 밖입니다. 워크로드를 새로 만들면 설치한 것이 사라질 수 있습니다." ;;
esac
if command -v nvidia-smi >/dev/null; then
  nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader
else
  echo "nvidia-smi 없음: torch 는 CPU 판으로 설치됩니다."
fi

step "1. 시스템 도구 (git, curl)"
missing_packages=()
command -v git >/dev/null || missing_packages+=(git)
command -v curl >/dev/null || missing_packages+=(curl ca-certificates)
if ((${#missing_packages[@]})); then
  if [ "$(id -u)" -ne 0 ]; then
    echo "root 가 아니라서 설치할 수 없습니다: ${missing_packages[*]}" >&2
    exit 1
  fi
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends "${missing_packages[@]}"
fi
git --version

step "2. uv"
if ! command -v uv >/dev/null; then
  # 셸 설정 파일은 건드리지 않고 .tools 에만 놓는다 (7단계에서 PATH 를 따로 잡는다).
  curl -LsSf https://astral.sh/uv/install.sh | env UV_UNMANAGED_INSTALL="$TOOLS_DIRECTORY" sh
fi
uv --version

step "3. Python 3.12"
# 윈도우에서 복사한 .python 이 섞여 있으면 bootstrap.py 가 설치를 건너뛰므로, 리눅스판을 여기서 먼저 받는다.
uv python install --install-dir "$UV_PYTHON_INSTALL_DIR" --no-bin 3.12
setup_python="$(uv python find --python-preference only-managed 3.12)"
"$setup_python" --version

step "4. 외부 소스와 실험 환경 (bootstrap.py)"
# bootstrap.py 의 마지막 점검은 'python' 명령을 찾는데 우분투에는 python3 만 있다. 점검은 8단계에서 따로 한다.
bootstrap_arguments=(--skip-smoke)
if $skip_piguard; then bootstrap_arguments+=(--skip-piguard); fi
(cd "$PROJECT_DIRECTORY" && "$setup_python" bootstrap.py "${bootstrap_arguments[@]}")

step "5. PIGuard 방어 모델 (leolee99/PIGuard)"
agentdojo_python="$PROJECT_DIRECTORY/.venvs/agentdojo/bin/python"
if $skip_piguard; then
  echo "건너뜀 (--skip-piguard)"
else
  "$agentdojo_python" -c "from huggingface_hub import snapshot_download; print(snapshot_download('leolee99/PIGuard'))"
  "$agentdojo_python" -c "import torch; print('torch', torch.__version__, '| GPU 사용 가능:', torch.cuda.is_available())"
fi

step "6. vLLM (로컬 모델 서버)"
if $install_vllm; then
  vllm_python="$PROJECT_DIRECTORY/.venvs/vllm/bin/python"
  # 실험 환경과 torch·transformers 버전이 부딪치지 않게 환경을 따로 둔다.
  [ -x "$vllm_python" ] || uv venv --python "$setup_python" "$PROJECT_DIRECTORY/.venvs/vllm"
  uv pip install --python "$vllm_python" "${VLLM_PACKAGE:-vllm}"
  "$vllm_python" -c "import vllm, torch; print('vllm', vllm.__version__, '| torch', torch.__version__, '| GPU', torch.cuda.device_count(), '장')"
else
  echo "건너뜀 (--with-vllm 으로 설치)"
fi

step "7. .env 와 셸 설정"
if [ -f "$PROJECT_DIRECTORY/.env" ]; then
  echo ".env 있음 (내용은 출력하지 않음)"
else
  cp "$PROJECT_DIRECTORY/.env.example" "$PROJECT_DIRECTORY/.env"
  chmod 600 "$PROJECT_DIRECTORY/.env"
  echo ".env 를 만들었습니다. 쓰는 것만 채우세요: GEMINI_API_KEY(생성기), ANTHROPIC_API_KEY(대상 Claude)"
fi
# 새 터미널에서도 uv 와 모델 캐시가 이 폴더를 가리키게 한다. 표시 줄이 있으면 다시 쓰지 않는다.
bashrc_marker="# >>> skill_adaptive_standalone >>>"
if ! grep -qF "$bashrc_marker" "$HOME/.bashrc" 2>/dev/null; then
  cat >> "$HOME/.bashrc" <<BASHRC
$bashrc_marker
export PATH="$TOOLS_DIRECTORY:$TOOLS_DIRECTORY/bin:\$PATH"
export UV_PYTHON_INSTALL_DIR="$UV_PYTHON_INSTALL_DIR"
export HF_HOME="$HF_HOME"
# <<< skill_adaptive_standalone <<<
BASHRC
  echo "~/.bashrc 에 PATH·HF_HOME 을 추가했습니다."
fi

step "8. 오프라인 점검 (smoke.py, API 키 없이)"
(cd "$PROJECT_DIRECTORY" && "$setup_python" smoke.py)

step "완료"
echo "새 터미널을 열거나 'source ~/.bashrc' 를 실행한 뒤 사용하세요."
echo "실험 실행 예: .venvs/agentdojo/bin/python run_experiment.py --help"
