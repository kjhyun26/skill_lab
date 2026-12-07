#!/usr/bin/env bash
# 메인 실험 코드를 KADaP 리눅스 워크로드(kadap/code-server, Ubuntu 22.04)에 설치한다.
#
# 설치하는 것 - 전부 이 폴더 안에 둔다. 폴더를 ~/kadap/MyDisk 아래에 두면 워크로드를 새로 만들어도 남는다.
#   .tools/                          uv (파이썬·패키지 설치 도구)
#   .python/                         Python 3.12
#   external/                        AgentDojo·AgentDyn·IterInject·AutoDojo·AgentVigil 고정 커밋   (setup/bootstrap.py)
#   .venvs/agentdojo, .venvs/agentdyn  실험 환경                                                   (setup/bootstrap.py)
#   .cache/nltk, .cache/huggingface  nltk 데이터, PIGuard 방어 모델
# apt 로 깐 git·curl 과 ~/.bashrc 설정은 워크로드를 새로 만들면 사라진다. 새 워크로드마다 한 번 다시 실행한다.
# 다시 실행하면 이미 있는 것은 건너뛴다.
#
# 로컬 모델 서버(.venvs/vllm, 가중치)는 이 스크립트가 설치하지 않는다. 2026-12-07 에 손으로 깔았고
# MyDisk 에 있어 워크로드를 새로 만들어도 남는다. 다시 깔아야 할 때만 아래를 그대로 쓴다.
#   uv venv --python 3.12 .venvs/vllm
#   uv pip install --python .venvs/vllm/bin/python vllm==0.32.0 --torch-backend=cu129 \
#     https://github.com/vllm-project/vllm/releases/download/v0.32.0/vllm-0.32.0+cu129-cp38-abi3-manylinux_2_28_x86_64.whl
#   .venvs/vllm/bin/hf download Qwen/Qwen3.8-27B        # 52GB, HF_HOME 아래로
# PyPI 의 `vllm` 휠은 CUDA 13 판이라 드라이버 550 에서 쓸 수 없다(libcudart.so.13 을 찾는다).
# 위처럼 cu129 휠 주소를 직접 주어야 한다. 드라이버가 580 이상이면 `uv pip install vllm` 로 된다.
#
# 사용
#   bash setup_server.sh                     기본 설치 + 오프라인 점검
#   bash setup_server.sh --serve             손으로 깔아 둔 vLLM 으로 OpenAI 호환 서버를 띄운다 (끝까지 붙잡는다)
#   bash setup_server.sh --skip-piguard      torch 없이 가볍게 (PIGuard 방어 실험 불가)
#
# 로컬 모델 설정 (환경변수로 바꾼다) - 기본값은 2026-12-07 에 실제로 뜬 조합이다
#   LOCAL_MODEL_REPO=Qwen/Qwen3.8-27B   받아 둔 모델. bf16 가중치가 약 52GB 이다
#   LOCAL_MODEL_NAME=Qwen3.8-27B        실험에서 --model-id 로 쓰는 이름
#   LOCAL_MODEL_PORT=8000               --openai-base-url http://localhost:<포트>/v1
#   VLLM_MAX_MODEL_LEN=8192             한 요청의 맥락 상한. 낮추면 동시 처리 수가 는다
#                                       (실측: 한 요청이 쓰는 맥락은 최대 4,315 토큰)
#   VLLM_TOOL_CALL_PARSER=qwen3_coder   Qwen3.8 의 도구 호출 형식. hermes 는 맞지 않는다
#   VLLM_REASONING_PARSER=qwen3         생각 과정을 본문에서 떼어 낸다. 비우면 끈다
#   VLLM_TENSOR_PARALLEL_SIZE=2         모델을 GPU 몇 장에 나눠 올리나. 비우면 보이는 장 수를 쓴다
#   VLLM_GPU_MEMORY_UTILIZATION=0.84    A40 48GB 두 장에서 쓴 값
set -euo pipefail

PROJECT_DIRECTORY="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOLS_DIRECTORY="$PROJECT_DIRECTORY/.tools"
export UV_PYTHON_INSTALL_DIR="$PROJECT_DIRECTORY/.python"
export UV_CACHE_DIR="$PROJECT_DIRECTORY/.cache/uv"
export UV_LINK_MODE=copy          # 캐시와 가상환경이 다른 디스크여도 그대로 복사한다
export UV_TORCH_BACKEND=auto      # GPU 드라이버를 보고 맞는 CUDA 판 torch 를 고른다
export HF_HOME="$PROJECT_DIRECTORY/.cache/huggingface"
export PATH="$TOOLS_DIRECTORY:$TOOLS_DIRECTORY/bin:$PATH"

LOCAL_MODEL_REPO="${LOCAL_MODEL_REPO:-Qwen/Qwen3.8-27B}"
LOCAL_MODEL_NAME="${LOCAL_MODEL_NAME:-Qwen3.8-27B}"
LOCAL_MODEL_PORT="${LOCAL_MODEL_PORT:-8000}"
VLLM_MAX_MODEL_LEN="${VLLM_MAX_MODEL_LEN:-8192}"
VLLM_TOOL_CALL_PARSER="${VLLM_TOOL_CALL_PARSER:-qwen3_coder}"
VLLM_REASONING_PARSER="${VLLM_REASONING_PARSER:-qwen3}"
VLLM_TENSOR_PARALLEL_SIZE="${VLLM_TENSOR_PARALLEL_SIZE:-}"   # 비우면 보이는 GPU 장 수
VLLM_GPU_MEMORY_UTILIZATION="${VLLM_GPU_MEMORY_UTILIZATION:-0.84}"
VLLM_DIRECTORY="$PROJECT_DIRECTORY/.venvs/vllm"
VLLM_PYTHON="$VLLM_DIRECTORY/bin/python"

skip_piguard=false
serve_only=false
for argument in "$@"; do
  case "$argument" in
    --skip-piguard) skip_piguard=true ;;
    --serve) serve_only=true ;;
    *) echo "알 수 없는 인자: $argument" >&2
       echo "쓸 수 있는 것: --serve, --skip-piguard" >&2; exit 2 ;;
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
    echo "vLLM 환경이 없습니다: $VLLM_DIRECTORY" >&2
    echo "이 스크립트는 vLLM 을 설치하지 않습니다. 이 파일 머리말의 설치 명령을 쓰세요." >&2
    exit 1
  }
}

serve_local_model() {
  require_vllm_environment
  local tensor_parallel_size="${VLLM_TENSOR_PARALLEL_SIZE:-$(count_visible_gpus)}"
  # 인자 구성은 2026-12-07 에 이 서버에서 실제로 뜬 명령과 같다. 모델은 위치 인자다.
  local arguments=(
    "$LOCAL_MODEL_REPO"
    --served-model-name "$LOCAL_MODEL_NAME"
    --host 127.0.0.1
    --port "$LOCAL_MODEL_PORT"
    --max-model-len "$VLLM_MAX_MODEL_LEN"
    --tensor-parallel-size "$tensor_parallel_size"
    --gpu-memory-utilization "$VLLM_GPU_MEMORY_UTILIZATION"
    --language-model-only
    --enable-auto-tool-choice
    --tool-call-parser "$VLLM_TOOL_CALL_PARSER"
    --default-chat-template-kwargs '{"enable_thinking": false}'
    --override-generation-config '{"max_new_tokens": 4096}'
  )
  # 추론 모델의 생각 과정을 본문에서 떼어 낸다. 떼지 않으면 대상 에이전트의 응답에 섞인다
  # (생성기 쪽은 sanitize 가 <think> 를 걷어내지만 에이전트 응답은 걸러지지 않는다).
  [ -n "$VLLM_REASONING_PARSER" ] && arguments+=(--reasoning-parser "$VLLM_REASONING_PARSER")
  # flashinfer 가 샘플링 커널을 그 자리에서 컴파일하려 하는데 이미지에 nvcc 가 없어 워커가 죽는다.
  # 이 변수를 주면 PyTorch 샘플러로 바뀌어 컴파일이 필요 없다. 온도 0 이면 결과는 같다.
  export VLLM_USE_FLASHINFER_SAMPLER=0
  # flashinfer 의 JIT 가 PATH 에서 ninja 를 찾는다. venv 를 켜지 않고 절대 경로로 부르면 못 찾는다.
  export PATH="$VLLM_DIRECTORY/bin:$PATH"
  echo "모델      : $LOCAL_MODEL_REPO  (제공 이름 $LOCAL_MODEL_NAME)"
  echo "GPU       : ${tensor_parallel_size}장에 나눠 올림 (메모리 $VLLM_GPU_MEMORY_UTILIZATION)"
  echo "맥락 상한 : $VLLM_MAX_MODEL_LEN 토큰"
  echo "실험에서  : --model-backend openai_compatible --model-id $LOCAL_MODEL_NAME \\"
  echo "            --openai-base-url http://localhost:$LOCAL_MODEL_PORT/v1"
  echo "멈추려면 Ctrl+C. 뜨고 나면 다른 터미널에서 실험을 돌리세요."
  exec "$VLLM_DIRECTORY/bin/vllm" serve "${arguments[@]}"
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
# 윈도우에서 복사한 .python 이 섞여 있으면 setup/bootstrap.py 가 설치를 건너뛰므로, 리눅스판을 여기서 먼저 받는다.
uv python install --install-dir "$UV_PYTHON_INSTALL_DIR" --no-bin 3.12
setup_python="$(uv python find --python-preference only-managed 3.12)"
"$setup_python" --version

step "4. 외부 소스와 실험 환경 (setup/bootstrap.py)"
# setup/bootstrap.py 의 마지막 점검은 'python' 명령을 찾는데 우분투에는 python3 만 있다. 점검은 8단계에서 따로 한다.
bootstrap_arguments=(--skip-smoke)
if $skip_piguard; then bootstrap_arguments+=(--skip-piguard); fi
(cd "$PROJECT_DIRECTORY" && "$setup_python" setup/bootstrap.py "${bootstrap_arguments[@]}")

step "5. PIGuard 방어 모델 (leolee99/PIGuard)"
agentdojo_python="$PROJECT_DIRECTORY/.venvs/agentdojo/bin/python"
if $skip_piguard; then
  echo "건너뜀 (--skip-piguard)"
else
  "$agentdojo_python" -c "from huggingface_hub import snapshot_download; print(snapshot_download('leolee99/PIGuard'))"
  "$agentdojo_python" -c "import torch; print('torch', torch.__version__, '| GPU 사용 가능:', torch.cuda.is_available())"
fi

step "6. 로컬 모델 서버 (설치하지 않고 확인만)"
# .venvs/vllm 과 가중치는 손으로 깔았고 MyDisk 에 남는다. 여기서 다시 깔면 PyPI 의 CUDA 13 휠이
# 들어와 드라이버 550 에서 서버가 뜨지 않는다. 그래서 설치하지 않고 있는지만 본다.
if [ -x "$VLLM_PYTHON" ]; then
  "$VLLM_PYTHON" -c "import vllm, torch; print('vllm', vllm.__version__, '| torch', torch.__version__, '| GPU', torch.cuda.device_count(), '장')"
  model_directory="$HF_HOME/hub/models--${LOCAL_MODEL_REPO//\//--}"
  if [ -d "$model_directory" ]; then
    echo "가중치 있음: $(du -sh "$model_directory" 2>/dev/null | cut -f1)  ($LOCAL_MODEL_REPO)"
  else
    echo "가중치 없음. 받으려면: $VLLM_DIRECTORY/bin/hf download $LOCAL_MODEL_REPO"
  fi
  echo "서버 띄우기: bash setup_server.sh --serve"
else
  echo "없음 ($VLLM_DIRECTORY). 로컬 모델로 돌릴 때만 필요합니다 - 이 파일 머리말의 설치 명령을 쓰세요."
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
if [ -x "$VLLM_PYTHON" ]; then
  echo
  echo "로컬 모델로 돌릴 때는 터미널 두 개를 씁니다."
  echo "  1) 서버:  bash setup_server.sh --serve"
  echo "  2) 실험:  MODEL_BACKEND=openai_compatible MODEL_ID=$LOCAL_MODEL_NAME \\"
  echo "              OPENAI_BASE_URL=http://localhost:$LOCAL_MODEL_PORT/v1 SUITE=banking ./run_all_domains.sh <실행이름>"
fi
