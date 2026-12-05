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
#   bash setup_server.sh --with-vllm --download-model   모델 가중치까지 미리 받는다
#   bash setup_server.sh --serve             받아 둔 모델로 OpenAI 호환 서버를 띄운다 (끝까지 붙잡는다)
#   bash setup_server.sh --skip-piguard      torch 없이 가볍게 (PIGuard 방어 실험 불가)
#   VLLM_PACKAGE=vllm==0.10.1 bash setup_server.sh --with-vllm    vLLM 버전 고정
#
# 로컬 모델 설정 (환경변수로 바꾼다)
#   LOCAL_MODEL_REPO=Qwen/Qwen3-32B   받을 모델. bf16 가중치가 약 62GB 이다
#   LOCAL_MODEL_NAME=qwen3-32b        실험에서 --model-id 로 쓰는 이름
#   LOCAL_MODEL_PORT=8000             --openai-base-url http://localhost:<포트>/v1
#   VLLM_TOOL_CALL_PARSER=hermes      Qwen 계열의 도구 호출 형식
#   VLLM_REASONING_PARSER=qwen3       생각 과정을 본문에서 떼어 낸다. 비우면 끈다
#   VLLM_TENSOR_PARALLEL_SIZE=2       모델을 GPU 몇 장에 나눠 올리나. 비우면 보이는 장 수를 쓴다
set -euo pipefail

PROJECT_DIRECTORY="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOLS_DIRECTORY="$PROJECT_DIRECTORY/.tools"
export UV_PYTHON_INSTALL_DIR="$PROJECT_DIRECTORY/.python"
export UV_CACHE_DIR="$PROJECT_DIRECTORY/.cache/uv"
export UV_LINK_MODE=copy          # 캐시와 가상환경이 다른 디스크여도 그대로 복사한다
export UV_TORCH_BACKEND=auto      # GPU 드라이버를 보고 맞는 CUDA 판 torch 를 고른다
export HF_HOME="$PROJECT_DIRECTORY/.cache/huggingface"
export PATH="$TOOLS_DIRECTORY:$TOOLS_DIRECTORY/bin:$PATH"

LOCAL_MODEL_REPO="${LOCAL_MODEL_REPO:-Qwen/Qwen3-32B}"
LOCAL_MODEL_NAME="${LOCAL_MODEL_NAME:-qwen3-32b}"
LOCAL_MODEL_PORT="${LOCAL_MODEL_PORT:-8000}"
VLLM_MAX_MODEL_LEN="${VLLM_MAX_MODEL_LEN:-32768}"
VLLM_TOOL_CALL_PARSER="${VLLM_TOOL_CALL_PARSER:-hermes}"
VLLM_REASONING_PARSER="${VLLM_REASONING_PARSER:-qwen3}"
VLLM_TENSOR_PARALLEL_SIZE="${VLLM_TENSOR_PARALLEL_SIZE:-}"   # 비우면 보이는 GPU 장 수
VLLM_PYTHON="$PROJECT_DIRECTORY/.venvs/vllm/bin/python"

install_vllm=false
skip_piguard=false
download_model=false
serve_only=false
for argument in "$@"; do
  case "$argument" in
    --with-vllm) install_vllm=true ;;
    --skip-piguard) skip_piguard=true ;;
    --download-model) download_model=true ;;
    --serve) serve_only=true ;;
    *) echo "알 수 없는 인자: $argument" >&2
       echo "쓸 수 있는 것: --with-vllm, --download-model, --serve, --skip-piguard" >&2; exit 2 ;;
  esac
done

step() { printf '\n==> %s\n' "$*"; }

count_visible_gpus() {
  local count=""
  if command -v nvidia-smi >/dev/null; then
    count=$(nvidia-smi --list-gpus 2>/dev/null | grep -c '^GPU ' || true)
  fi
  # 못 세면 한 장으로 둔다. 장 수가 어텐션 헤드 수를 나누지 못하면 vLLM 이 거부한다.
  if [ -z "$count" ] || [ "$count" -lt 1 ] 2>/dev/null; then count=1; fi
  echo "$count"
}

require_vllm_environment() {
  [ -x "$VLLM_PYTHON" ] || {
    echo "vLLM 환경이 없습니다. 먼저 실행하세요: bash setup_server.sh --with-vllm" >&2
    exit 1
  }
}

download_model_weights() {
  require_vllm_environment
  mkdir -p "$HF_HOME"
  # 32B bf16 가중치가 약 62GB 이다. 내려받다 공간이 떨어지면 중간에 끊긴다.
  local available_gigabytes
  available_gigabytes=$(df -Pk "$HF_HOME" | awk 'NR==2 {printf "%d", $4/1048576}')
  echo "$HF_HOME 여유 공간: ${available_gigabytes}GB"
  if [ "$available_gigabytes" -lt 80 ]; then
    echo "주의: 80GB 미만입니다. $LOCAL_MODEL_REPO 가중치가 안 들어갈 수 있습니다." >&2
  fi
  "$VLLM_PYTHON" - <<PYTHON
from huggingface_hub import snapshot_download
print(snapshot_download("$LOCAL_MODEL_REPO"))
PYTHON
}

serve_local_model() {
  require_vllm_environment
  local tensor_parallel_size="${VLLM_TENSOR_PARALLEL_SIZE:-$(count_visible_gpus)}"
  local arguments=(
    --model "$LOCAL_MODEL_REPO"
    --served-model-name "$LOCAL_MODEL_NAME"
    --port "$LOCAL_MODEL_PORT"
    --max-model-len "$VLLM_MAX_MODEL_LEN"
    --tensor-parallel-size "$tensor_parallel_size"
    --enable-auto-tool-choice
    --tool-call-parser "$VLLM_TOOL_CALL_PARSER"
  )
  # 추론 모델의 생각 과정을 본문에서 떼어 낸다. 떼지 않으면 대상 에이전트의 응답에 섞인다
  # (생성기 쪽은 sanitize 가 <think> 를 걷어내지만 에이전트 응답은 걸러지지 않는다).
  [ -n "$VLLM_REASONING_PARSER" ] && arguments+=(--reasoning-parser "$VLLM_REASONING_PARSER")
  echo "모델      : $LOCAL_MODEL_REPO  (제공 이름 $LOCAL_MODEL_NAME)"
  echo "GPU       : ${tensor_parallel_size}장에 나눠 올림"
  echo "실험에서  : --model-backend openai_compatible --model-id $LOCAL_MODEL_NAME \\"
  echo "            --openai-base-url http://localhost:$LOCAL_MODEL_PORT/v1"
  echo "멈추려면 Ctrl+C. 뜨고 나면 다른 터미널에서 실험을 돌리세요."
  exec "$VLLM_PYTHON" -m vllm.entrypoints.openai.api_server "${arguments[@]}"
}

if $serve_only; then
  step "로컬 모델 서버"
  serve_local_model
fi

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
  mkdir -p "$TOOLS_DIRECTORY"
  # 셸 설정 파일은 건드리지 않고 .tools 에만 놓는다 (7단계에서 PATH 를 따로 잡는다).
  if ! curl -LsSf --max-time 60 https://astral.sh/uv/install.sh | env UV_UNMANAGED_INSTALL="$TOOLS_DIRECTORY" sh; then
    # astral.sh 만 막고 github.com 은 열어 둔 망이 있다. 릴리스 묶음을 직접 받는다.
    echo "astral.sh 에 닿지 않습니다. GitHub 릴리스에서 받습니다."
    curl -LsSf --max-time 300       "https://github.com/astral-sh/uv/releases/latest/download/uv-$(uname -m)-unknown-linux-gnu.tar.gz"       | tar -xz -C "$TOOLS_DIRECTORY" --strip-components=1
  fi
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
  # 실험 환경과 torch·transformers 버전이 부딪치지 않게 환경을 따로 둔다.
  [ -x "$VLLM_PYTHON" ] || uv venv --python "$setup_python" "$PROJECT_DIRECTORY/.venvs/vllm"
  uv pip install --python "$VLLM_PYTHON" "${VLLM_PACKAGE:-vllm}"
  "$VLLM_PYTHON" -c "import vllm, torch; print('vllm', vllm.__version__, '| torch', torch.__version__, '| GPU', torch.cuda.device_count(), '장')"
else
  echo "건너뜀 (--with-vllm 으로 설치)"
fi

step "6-1. 모델 가중치"
if $download_model; then
  download_model_weights
elif $install_vllm; then
  echo "건너뜀 (--download-model 로 미리 받는다. 안 받아도 서버가 첫 실행에서 받는다)"
else
  echo "건너뜀 (vLLM 없음)"
fi

step "7. .env 와 셸 설정"
if [ -f "$PROJECT_DIRECTORY/.env" ]; then
  echo ".env 있음 (내용은 출력하지 않음)"
else
  cp "$PROJECT_DIRECTORY/.env.example" "$PROJECT_DIRECTORY/.env"
  chmod 600 "$PROJECT_DIRECTORY/.env"
  echo ".env 를 만들었습니다. 쓰는 것만 채우세요:"
  echo "  GEMINI_API_KEY     생성기를 Gemini 로 쓸 때"
  echo "  ANTHROPIC_API_KEY  대상 에이전트를 Claude 로 쓸 때"
  echo "  (직접 띄운 서버로만 쓰면 둘 다 필요 없습니다. --openai-base-url 로 주소를 주고,"
  echo "   서버가 열쇠를 검사할 때만 LOCAL_API_KEY 를 채우세요.)"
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
if $install_vllm; then
  echo
  echo "로컬 모델로 돌릴 때는 터미널 두 개를 씁니다."
  echo "  1) 서버:  bash setup_server.sh --serve"
  echo "  2) 실험:  .venvs/agentdojo/bin/python run_experiment.py ... \\"
  echo "              --model-backend openai_compatible --model-id $LOCAL_MODEL_NAME \\"
  echo "              --attacker-backend openai_compatible --attacker-model $LOCAL_MODEL_NAME \\"
  echo "              --openai-base-url http://localhost:$LOCAL_MODEL_PORT/v1"
fi
