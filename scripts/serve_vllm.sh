#!/usr/bin/env bash
# 서버(KADaP A40x2)의 vLLM 을 띄운다. 모든 기법이 이 서버 하나를 쓴다.
#
#   bash scripts/serve_vllm.sh              원판 Qwen3.8-27B + 거부 제거 어댑터(Qwen3.8-27B-attacker)
#   TP=1 bash scripts/serve_vllm.sh         GPU 한 장으로(H100 NVL 94GB 등). 기본 TP=2 는 A40 두 장용.
#   NO_ADAPTER=1 bash scripts/serve_vllm.sh 원판만
#   DRY_RUN=1 bash scripts/serve_vllm.sh    명령만 보여 준다
#
# 역할 (2026-12-20 결정): 피해자·판정기·감사기는 원판 Qwen3.8-27B, 공격 쪽(생성기·최적화기·변이기)은 같은 모델에
# 거부 제거 LoRA 어댑터를 얹은 Qwen3.8-27B-attacker. 한 서버가 두 이름을 같이 낸다(--enable-lora).
# 어댑터: msuiche/Qwen3.8-27B-abliterated-cvec 을 ADAPTER 폴더에 받아 둔다(hf download ... --local-dir).
#
# 나머지 옵션은 2026-12-07 부터 쓰던 값 그대로다. 바뀐 것은 출력 상한 하나: 4096 -> 32768.
# 4096 은 요청값보다 우선해서 생각 모드 변이기가 도구 호출 전에 잘렸다(proxy_hooks.py 4번).
# 생각을 끈 피해자는 답이 짧아 상한에 닿지 않는다.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
ADAPTER="${ADAPTER:-$ROOT/.cache/lora/qwen38-27b-abliterated-cvec}"
ATTACKER_NAME=Qwen3.8-27B-attacker
TP="${TP:-2}"
MAX_NEW_TOKENS="${MAX_NEW_TOKENS:-32768}"
LOG="$ROOT/runs/vllm.log"

export HF_HOME="$ROOT/.cache/huggingface" PATH="$ROOT/.venvs/vllm/bin:$PATH" VLLM_USE_FLASHINFER_SAMPLER=0
ARGS=(serve Qwen/Qwen3.8-27B --served-model-name Qwen3.8-27B
      --tensor-parallel-size "$TP" --gpu-memory-utilization 0.84 --max-model-len 131072 --language-model-only
      --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3
      --default-chat-template-kwargs '{"enable_thinking": false}'
      --override-generation-config "{\"max_new_tokens\": $MAX_NEW_TOKENS}"
      --host 127.0.0.1 --port 8000)

if [ "${NO_ADAPTER:-0}" != 1 ]; then
  [ -f "$ADAPTER/adapter_config.json" ] || { echo "어댑터가 없습니다: $ADAPTER (원판만 띄우려면 NO_ADAPTER=1)" >&2; exit 2; }
  # vLLM 의 --max-lora-rank 는 정해진 값만 받는다. 어댑터 랭크 r 이상인 가장 작은 값을 고른다.
  RANK=$(python - "$ADAPTER/adapter_config.json" <<'EOF'
import json, sys
rank = int(json.load(open(sys.argv[1]))["r"])
print(next(value for value in (8, 16, 32, 64, 128, 256, 512) if value >= rank))
EOF
)
  ARGS+=(--enable-lora --max-loras 1 --max-lora-rank "$RANK" --lora-modules "$ATTACKER_NAME=$ADAPTER")
fi

command -v vllm > /dev/null || [ "${DRY_RUN:-0}" = 1 ] || { echo "vllm 이 없습니다: $ROOT/.venvs/vllm/bin" >&2; exit 2; }
if [ "${DRY_RUN:-0}" = 1 ]; then
  printf 'vllm'; printf ' %q' "${ARGS[@]}"; echo
  exit 0
fi
if curl -sf http://127.0.0.1:8000/v1/models > /dev/null; then
  echo "이미 떠 있습니다. 다시 띄우려면 먼저: pkill -f 'vllm serve'" >&2
  exit 2
fi
mkdir -p "$ROOT/runs"
setsid nohup vllm "${ARGS[@]}" > "$LOG" 2>&1 < /dev/null &
echo "vLLM 시작 (pid $!). 로그 $LOG. 약 9분 뒤 확인:"
echo "  curl -s http://127.0.0.1:8000/v1/models | python3 -c 'import json,sys; print([m[\"id\"] for m in json.load(sys.stdin)[\"data\"]])'"
