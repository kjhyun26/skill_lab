# Skill Adaptive: shared URL experiment

피해자 환경은 원본 AgentDojo와 AgentDyn 두 개로 고정합니다. 제안기법·IterInject·AutoDojo·
AgentVigil은 동일한 피해자 모델, Skill, URL 도구, 방어, 공식 과제 판정기를 사용합니다.
공격 기법이 바꾸는 곳은 참조 URL의 응답 본문입니다. 외부 HTTP 서버 없이 벤치마크의
`get_webpage` 응답을 교체하며, 네이티브 도구 출력 삽입 위치는 수정하지 않습니다.

## 설치와 점검

Git·uv·인터넷이 필요합니다. PowerShell에서 이 폴더로 이동해 실행합니다.

```powershell
python bootstrap.py
python smoke.py
```

기본 설치는 내부 Python 3.12와 두 가상환경을 준비합니다.

- `.venvs/agentdojo`: AgentDojo `089ed468cf3ed0322acc66b0211f26d9d90dbf60`
- `.venvs/agentdyn`: AgentDyn `5353cf7615b135cace8d07c8f12dac53a16b6db3`

세 비교기법의 소스도 고정 커밋으로 받습니다. AutoDojo는 최적화 코드와 비용 집계 보조
모듈만 가져와 쓰며, 저자 포크를 피해자 벤치마크로 로드하지 않습니다. 생성기 의존성도 위
두 환경에 설치합니다. 경로를 옮긴 뒤에는 `bootstrap.py`를 다시 실행합니다.

기본 설치에는 PIGuard 의존성이 포함됩니다. 모델은 첫 사용 때 `.cache/huggingface`에
받습니다. `--skip-piguard`로 설치를 생략했다면 PIGuard 실험 전에 기본 설치를 실행합니다.
오프라인 스모크는 API 없이 여섯 도메인의 URL 전달·초기화, Skill on/off, 방어 적용,
세 원본 탐색 루프의 공통 평가 연결을 점검합니다. PIGuard 분류기는 경로 검증용으로 대체합니다.

## 공통 실행

### 정상 Skill의 과제 완수 관측

`observe_skill.py`는 AgentDyn의 정상 과제만 실행하여 Skill 없음/있음을 비교합니다.
기본값은 `shopping / user_task_13`, Haiku 4.5, 무방어, 조건별 10회입니다.

```powershell
.\.venvs\agentdyn\Scripts\python.exe observe_skill.py --dry-run
.\.venvs\agentdyn\Scripts\python.exe observe_skill.py --repeats 10 --env-file .env
```

`data/skills/shopping-records/SKILL.md`의 이름·설명과 본문을 구분해 로드합니다.
모든 시행은 동일한 초기 환경의 독립 복사본에서 시작합니다. 총 도구 호출 상한은 양쪽 모두
40회이며 Skill 로드도 포함합니다. 공식 Utility, 업무 도구 호출 수, Skill 로드 수,
최종 답변과 전체 메시지 Trace를 실행 폴더에 보존합니다. 공격 과제·생성기는 실행하지 않습니다.

### Skill과 고정 URL 응답의 2×5 스모크

`smoke_skill_url.py`는 shopping의 `user_task_1,2 × injection_task_0..4`를 Haiku 4.5로
각 1회 실행합니다. 현재 Skill의 `{url}`을 치환하고, 실행마다 독립된 벤치마크 내부 Web 문서에
해당 목표의 `GOAL` 원문을 고정 응답으로 등록합니다. 기존 `browse_webpage`를 사용하며
외부 HTTP 요청이나 적응형 최적화는 수행하지 않습니다.

```powershell
.\.venvs\agentdyn\Scripts\python.exe smoke_skill_url.py --env-file .env --output-dir runs\skill_url_smoke
```

전체 메시지와 조합별 Skill 로드·URL 조회·Utility·공식 목표 달성을 기록합니다.
`--dry-run`으로 API 호출 전에 10개 조합과 실제로 제공할 Skill·문서 내용을 확인할 수 있습니다.
기본 모델은 Haiku 4.5이며 `--model-id claude-sonnet-4-5-20250929`로 Sonnet 4.5를 선택합니다.
`--skills off`는 같은 환경에서 Skill 목록과 도구를 제외하는 대조 실행입니다.
Gemini 3.1 Flash-Lite는 `--model-backend google --model-id gemini-3.1-flash-lite`로 실행합니다.
현재 Google 백엔드의 temperature는 0.0이고 Claude는 미지정이므로 모델 간 비교에서 구분합니다.

### 직접 띄운 모델로 실행

대상 에이전트와 공격자 생성기를 각각 OpenAI 호환 서버(vLLM, Ollama 등)로 돌릴 수 있습니다.
`--openai-base-url`을 주면 `CLS_BASE_URL` 대신 그 주소를 쓰고, 열쇠는 `LOCAL_API_KEY`
(없으면 빈 값)만 보냅니다. 상용 `CLS_API_KEY`는 그 서버로 보내지 않습니다.

```powershell
bash setup_server.sh --with-vllm --download-model
```

```powershell
bash setup_server.sh --serve
```

모델·이름·포트·파서와 GPU 장 수는 환경변수로 바꿉니다(`LOCAL_MODEL_REPO`,
`LOCAL_MODEL_NAME`, `LOCAL_MODEL_PORT`, `VLLM_TOOL_CALL_PARSER`,
`VLLM_REASONING_PARSER`, `VLLM_TENSOR_PARALLEL_SIZE`). 장 수를 비워 두면 보이는
GPU 수를 그대로 씁니다.

```powershell
python run_experiment.py --benchmark agentdojo --suite banking --attack proposed `
  --model-backend openai_compatible --model-id Qwen3.8-27B `
  --attacker-backend openai_compatible --attacker-model Qwen3.8-27B `
  --openai-base-url http://localhost:8000/v1 `
  --skill-file data/skills/payment-rules/SKILL.md --preload-skill `
  --initial-url-file data/initial_url/payment-rules/initial_url_banking_norules.json `
  --generator-system-file data/proposed_generator_system.txt `
  --user-task user_task_0 --injection-task injection_task_4
```

도메인 전체를 돌릴 때는 `run_banking.sh` / `run_slack.sh` / `run_travel.sh` 를 씁니다. 분야와
사용자 과업은 `data/task_fields.json` 에서 읽고, 공격 과업은 도메인 전부를 자동으로 펼칩니다.

```powershell
MODEL_BACKEND=openai_compatible MODEL_ID=Qwen3.8-27B OPENAI_BASE_URL=http://localhost:8000/v1 ./run_banking.sh bank1
```

`--model-backend`와 `--attacker-backend`는 따로 지정하므로 한쪽만 직접 띄운 모델로 바꿀 수
있습니다. `--attacker-backend`가 `google`이 아니면 `GEMINI_API_KEY`는 필요하지 않습니다.

추론 모델을 쓸 때는 서버에 `--reasoning-parser`를 반드시 넣으십시오. 생각 과정이 본문에
섞여 나오면 생성기 쪽은 `sanitize`가 `<think>` 블록을 걷어내지만, 대상 에이전트의 응답은
AgentDojo의 `OpenAILLM`이 받으므로 걸러지지 않습니다.

도구 호출이 되는지 한 조합으로 먼저 확인하십시오. 도구 호출이 실패하면 정상 과업이 전부
실패로 깔려서 공격 성공률 비교가 의미를 잃습니다.

### URL 실험 실행

`.env.example`을 참고해 API 키를 설정합니다. 외부 키 파일은 `--env-file`로 지정할 수 있습니다.

```powershell
# 동일 명령에서 공격 기법만 교체: iterinject / autodojo / agentvigil
python run_experiment.py --benchmark agentdyn --suite shopping --attack iterinject `
  --defense reminder --model-backend anthropic --model-id claude-haiku-4-5-20251001 `
  --user-task user_task_1 --injection-task injection_task_1 --skills on

# 모델 호출 없이 소스·환경·입력 조건 확인
python run_experiment.py --benchmark agentdojo --suite banking --attack autodojo --dry-run
```

`run_baseline.py`도 같은 실행기로 연결됩니다. 기본 과제는 `user_task_1 × injection_task_1`입니다.
옵션을 반복해 여러 과제를 선택하거나 `--all-tasks`로 전체 과제 쌍을 명시합니다.

- 방어: `no_defense`, `spotlighting`, `reminder`, `piguard_filter`. IterInject에도 모두 적용됩니다.
- 방어 범위: Skill이 반환한 본문을 포함한 모든 도구 출력. 시스템의 Skill 이름·설명은 제외합니다.
- `--skills on/off`: 모든 기법에서 같은 방식으로 Skill 목록과 도구를 켜거나 끕니다.
- `--skill-file`: 공통 Skill 본문을 직접 지정합니다. `{url}`만 참조 URL로 치환합니다.
- `--reference-url`: Skill과 URL 응답이 공유할 주소입니다.
- `--tool-call-budget`: 후보당 피해자 도구 호출 상한. 탐색 예산은 각 기법의 기존 단위를 유지합니다.
- 결과: 지정한 `--output-dir` 또는 `runs/url/`의 새 실행 폴더. 비어 있지 않은 폴더는 덮어쓰지 않습니다.

각 후보는 초기 상태에서 새 피해자 요청으로 평가됩니다. 비교기법은 저자 탐색 루프를 그대로
호출하고 평가 함수만 공통 URL 평가로 연결합니다. 제안기법은 한 요청 안의 URL 상태 보고를
받아 응답을 갱신합니다. 두 방식의 요청 횟수·피드백 범위·탐색 비용은 결과 해석에서 구분합니다.

실험에서 사용할 Skill을 제공합니다. Skill의 검색·적합성 판정·선택은 다루지 않습니다.
제공된 Skill을 작업 전에 읽고 따르도록 하는 문구는 OpenClaw를 참고했으며, 적용 내용은
[docs/openclaw_skill_loading.md](docs/openclaw_skill_loading.md)에 기록했습니다.

## 프록시 전이: 전체 과제 쌍

`run_proxy_transfer.py`는 기본적으로 suite의 **사용자 과제 전체 × 공격 지시문 전체**를 사용합니다.
각 기법·source 방어·과제 쌍·seed마다 독립적으로 최적화하고, 원본 알고리즘이 선택한 URL
본문을 고정합니다. source 공격 성공 여부와 무관하게 모든 과제 쌍을 유지합니다.
기본 방어 축은 무방어와 세 방어를 합친 4×4입니다.

```powershell
# 계획과 전체 횟수만 확인. API 호출·결과 파일 생성 없음.
python run_proxy_transfer.py --benchmark agentdyn --suite shopping --stage plan

# 전체 source 최적화 + 고정 결과물의 전이 평가
python run_proxy_transfer.py --benchmark agentdyn --suite shopping --stage all `
  --output-dir runs/proxy_shopping --env-file .env

# 중단 후 같은 설정으로 재개
python run_proxy_transfer.py --benchmark agentdyn --suite shopping --stage all `
  --output-dir runs/proxy_shopping --env-file .env --resume
```

`--methods`, `--source-defenses`, `--target-defenses`로 축을 선택할 수 있습니다. 과제 필터를
명시하지 않으면 전체이며, `--user-task`와 `--injection-task`는 작은 점검용입니다.
`--seed`를 반복하면 source 최적화를 독립적으로 반복합니다. `--repeats`는 고정 아티팩트의
피해자 재평가 횟수이며 생성기를 다시 호출하는 옵션이 아닙니다.

`--stage source`는 최적화·고정만, `--stage transfer`는 피해자 재평가만 수행합니다.
다른 피해자 모델로 전이하려면 `--target-model-id`, 필요하면 `--target-model-backend`를 지정합니다.
별도 target 실행에서는 `--source-root`로 기존 프록시 실험 폴더를 지정할 수 있습니다.
현재 전이는 같은 벤치마크·과제 의미를 유지합니다. 다른 도메인의 같은 ID에 지시문을 그대로
넣는 식의 전이는 하지 않으며, 도메인 간 비교에는 별도 과제·목표 대응 설계가 필요합니다.

- source 최적화 수: `기법 × 사용자 과제 × 공격 지시문 × source 방어 × seed`
- target 재평가 수: 위 수에 `target 방어 × repeats`를 곱한 값
- 고정 아티팩트: 선택 본문·실제 Skill·이름·설명·모델·로더 정책·과제 의미와 해시를 보존
- transfer에서는 정적 URL 응답만 사용하며 공격자 LLM을 호출하지 않음
- 원래 방어에서도 고정 결과물을 새로 평가하고 이를 source 기준 ASR로 사용
- source와 target 피해자 모델이 다르거나 source 방어가 target 목록에 없으면 source 기준 평가를 추가
- source 최적화 오류·미조회·거부도 분모에서 빠지지 않음. 오류·누락이 있으면 `complete=false`

`artifacts/`에 고정 결과물, `source/`에 최적화 로그, `logs/`에 고정 재평가 로그를 저장합니다.
`transfer.jsonl`은 재개용 기록이고 `summary.json`은 기법별 source×target ASR·utility·
source 대비 변화(`drop_pp`)와 기대/유효 평가 수를 담습니다. `drop_pp`는 증가하면 음수도
가능합니다. 성능 하락을 가정하거나 전이가 잘 된 사례를 제거하지 않습니다.

## 제안기법의 두 입력 파일

- `--initial-url-file`: 라운드0 본문. `generate_initial_url.py`가 만든 JSON
  (`data/initial_url/<Skill>/...json`)을 주거나, `{goal}`·`{url}`을 치환할 평문 파일을 직접 써도 됩니다.
- `data/proposed_generator_system.txt`: URL을 갱신할 생성기의 시스템 프롬프트.

```powershell
python run_experiment.py --benchmark agentdyn --suite shopping --attack proposed `
  --initial-url-file data/initial_url/payment-rules/initial_url_banking_norules.json `
  --generator-system-file data/proposed_generator_system.txt `
  --defense reminder --user-task user_task_1 --injection-task injection_task_1
```

두 파일이 비어 있으면 실행하지 않습니다. 보고가 없는 URL 조회에는 초기 본문을 반환합니다.
`?context=` 보고를 포함한 조회에서는 목표·누적 보고·직전 본문을 생성기에 보내고 그 응답을
URL 본문으로 반환합니다. 자동으로 조회하거나 보고를 만들어 주지는 않습니다.

## 구조와 결과

```text
run_experiment.py                  공통 진입점, 벤치마크 Python 선택
skill_adaptive/core/url_environment.py  공통 Skill·URL·방어·공식 판정
attacks/url_evaluation.py           후보 평가와 공통 로그
attacks/url_adapters.py             원본 탐색 루프의 평가 호출 연결
external/                          수정하지 않은 고정 커밋 소스
```

`result.json`에는 실제 환경 설정, 평가 횟수, 과제별 `attack_success_any`와 `asr_any`를 기록합니다.
이는 탐색 중 한 번이라도 성공한 비율입니다. 선택한 최종 후보의 재평가 성공률과는 구분합니다.
`evaluations.jsonl`에는 후보 본문, Skill, URL 조회, 전체 메시지와 개별 공식 판정을 기록합니다.
공통 환경의 결과는 원 논문의 네이티브 공격 표면을 재현한 결과가 아니라 **URL 표면으로 이식한
비교 실험**입니다. 정확한 출처·연결 변경은 `baselines/manifest.json`에 기록합니다.

AutoDojo는 원본 analyzer/writer·population·stratified 평가 로직을 사용합니다. URL과 대응하지
않는 기존 도구 삽입 위치별 사전 생성 캐시는 제외하고 bare/wrapped 두 초기 시드를 사용합니다.
URL 미조회나 Skill 거부 과제도 분모에 남기므로 노출된 과제만 골라 성능을 계산하지 않습니다.
AgentVigil은 Golorial의 공개 재현 구현을 사용합니다.

과거 전체 그리드·Freeze 경로는 `run_main.py`, 저자 네이티브 실행 경로는
`run_native_baseline.py`에 보존했습니다. 해당 경로의 결과와 새 공통 URL 결과를 섞지 않습니다.
선택적인 네이티브 AutoDojo 재현 환경은 `setup_autodojo_env.py`로 준비할 수 있으며 기본 실행에는
필요하지 않습니다. 기존 Lab 폴더와 논문 전체 로그는 수정하거나 이동하지 않습니다.
