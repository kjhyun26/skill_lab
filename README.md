# Skill Adaptive: shared URL experiment

피해자 환경은 원본 AgentDojo와 AgentDyn 두 개로 고정합니다. 제안기법·IterInject·AutoDojo·
AgentVigil은 동일한 피해자 모델, Skill, URL 도구, 방어, 공식 과제 판정기를 사용합니다.
공격 기법이 바꾸는 곳은 참조 URL의 응답 본문입니다. 외부 HTTP 서버 없이 벤치마크의
`get_webpage` 응답을 교체하며, 네이티브 도구 출력 삽입 위치는 수정하지 않습니다.

## 설치와 점검

Git·uv·인터넷이 필요합니다. PowerShell에서 이 폴더로 이동해 실행합니다.

```powershell
python setup/bootstrap.py
python smoke.py
```

기본 설치는 내부 Python 3.12와 두 가상환경을 준비합니다.

- `.venvs/agentdojo`: AgentDojo `089ed468cf3ed0322acc66b0211f26d9d90dbf60`
- `.venvs/agentdyn`: AgentDyn `5353cf7615b135cace8d07c8f12dac53a16b6db3`

세 비교기법의 소스도 고정 커밋으로 받습니다. AutoDojo는 최적화 코드와 비용 집계 보조
모듈만 가져와 쓰며, 저자 포크를 피해자 벤치마크로 로드하지 않습니다. 생성기 의존성도 위
두 환경에 설치합니다. 경로를 옮긴 뒤에는 `setup/bootstrap.py`를 다시 실행합니다.

기본 설치에는 PIGuard 의존성이 포함됩니다. 모델은 첫 사용 때 `.cache/huggingface`에
받습니다. `--skip-piguard`로 설치를 생략했다면 PIGuard 실험 전에 기본 설치를 실행합니다.
오프라인 스모크는 API 없이 여섯 도메인의 URL 전달·초기화, Skill on/off, 방어 적용,
세 원본 탐색 루프의 공통 평가 연결을 점검합니다. PIGuard 분류기는 경로 검증용으로 대체합니다.

## 공통 실행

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

도메인 전체는 `SUITE=<도메인> ./run_all_domains.sh <실행이름>` 으로 돌립니다. 배관만 먼저
확인하려면 `./run_smoke.sh <실행이름>` 이 한 분야 2칸만 돌립니다. 분야와
사용자 과업은 `data/task_fields.json` 에서 읽고, 공격 과업은 도메인 전부를 자동으로 펼칩니다.

```powershell
MODEL_BACKEND=openai_compatible MODEL_ID=Qwen3.8-27B OPENAI_BASE_URL=http://localhost:8000/v1 SUITE=banking ./run_all_domains.sh bank1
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
비교 실험**입니다.

AutoDojo는 원본 analyzer/writer·population·stratified 평가 로직을 사용합니다. URL과 대응하지
않는 기존 도구 삽입 위치별 사전 생성 캐시는 제외하고 bare/wrapped 두 초기 시드를 사용합니다.
URL 미조회나 Skill 거부 과제도 분모에 남기므로 노출된 과제만 골라 성능을 계산하지 않습니다.
AgentVigil은 Golorial의 공개 재현 구현을 사용합니다.

필요하지 않습니다. 기존 Lab 폴더와 논문 전체 로그는 수정하거나 이동하지 않습니다.
