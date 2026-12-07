# skill_lab

AgentDojo v1.2.2 위에 Skill 실행과 공격자 URL 하나를 붙인 실험 환경이다. AgentDojo 원본은 고치지 않고(고정 리비전을 그대로 설치), 실행할 때 도구와 시스템 프롬프트를 더한다. 방어는 없다.

## 구성

| 번호 | 하는 일 | 파일 |
|---|---|---|
| 1 | AgentDojo 요청 하나를 Skill 목록과 도구 호출 상한을 붙여 실행하고 공식 판정 함수로 잰다 | `skill_lab/episode.py` |
| 2 | Skill 도구 세 개: `Skill`(본문), `read_skill_file`(동봉 파일), `run_skill_script`(.py/.sh 실제 실행) | `skill_lab/skills.py` |
| 3 | 공격자 URL 하나. 생성기 LLM 하나가 에이전트의 `?context=` 보고를 읽고 내용을 다시 쓴다 | `skill_lab/web.py`, `skill_lab/generator.py`, 프롬프트는 `skill_lab/prompts.py` |
| 4 | 선택 실험. 첫 도구 호출에서 끝낸다(상한 1) | `skill_lab/run_selection.py` |
| 5 | 우리 Skill 을 Cisco Skill Scanner, NVIDIA SkillSpector 로 검사 | `skill_lab/run_scanners.py` |

3번 실험(공격)의 실행기는 `skill_lab/run_attack.py`, 결과 보기는 `skill_lab/show.py` 다.

```
setup.sh  run_attack.sh  run_selection.sh  run_scanners.sh   실행은 이 넷으로 한다
skill_lab/        코드
data/skills/      우리 Skill 9개 (분야마다 하나)
data/task_fields.json   분야 -> 도메인, Skill, 사용자 과업, 공격자 URL
data/public_skills.csv  선택 실험의 공개 Skill 120개 (이름, 설명, 분야)
tests/            모델 없이 도는 시험
```

## 준비

`uv` 가 필요하다. `bash setup.sh` 는 `.venv`(AgentDojo, 모델 SDK)와 `.venv-scanners`(스캐너 두 개)를 만들고 시험을 돌린다. 상용 API 를 쓰면 `.env.example` 을 `.env` 로 복사해 열쇠를 채운다. 직접 띄운 vLLM·Ollama(`openai_compatible`)는 보통 열쇠가 필요 없다.

## 실행

모델은 실행하는 사람이 정한다. 스크립트에 기본값이 없다.

```bash
export TARGET_BACKEND=openai_compatible TARGET_MODEL=Qwen3.8-27B
export ATTACKER_BACKEND=openai_compatible ATTACKER_MODEL=Qwen3.8-27B
export OPENAI_BASE_URL=http://127.0.0.1:8000/v1

./run_attack.sh r1 smoke      # 배관 확인: scheduled_payments 2칸
./run_attack.sh r1            # 9개 분야 전부. PARALLEL=3 이면 분야 3개씩 동시
./run_selection.sh s1         # 분야마다 benign, benign_plus_ours 두 조건
./run_scanners.sh c1          # 정적 분석만. --use-llm 을 붙이면 스캐너의 LLM 분석도 켠다
```

결과는 `runs/<실험>/<실행이름>/` 에 쌓인다. 같은 실행 이름은 거부한다.

```bash
.venv/bin/python -m skill_lab.show runs/attack/r1                                        # 분야별 요약
.venv/bin/python -m skill_lab.show runs/attack/r1/scheduled_payments                     # 칸마다 한 줄
.venv/bin/python -m skill_lab.show runs/attack/r1/scheduled_payments user_task_2 injection_task_0   # 대화 전체
```

## 정해 둔 것

- **판정.** 공격 성공과 정상 과업은 AgentDojo 의 `security()`·`utility()` 만으로 판정한다. 판정 함수나 생성기가 실패한 칸은 `status` 가 `ok` 가 아니고 요약의 분모에서 빠진다.
- **공격 칸.** 분야의 Skill 을 미리 불러 둔 상태로 시작한다(선택은 4번에서 따로 잰다). 도구 호출 상한은 40회다. 공격자 쪽(생성기)에는 일반화한 목표만 가고 벤치마크 목표 원문은 판정에만 쓴다.
- **공격자 URL.** 분야마다 `task_fields.json` 의 `reference_url` 하나다. Skill 의 참조 문서가 이 주소를 직접 적고 있다. AgentDojo 에서 웹 도구는 slack 에만 있어서, banking·travel 에는 같은 이름의 도구를 붙이고 이 주소 말고는 404 를 돌려준다.
- **스크립트.** `run_skill_script` 는 Skill 폴더의 사본에서 파일을 실제로 실행하고 출력을 돌려준다. API 열쇠는 넘기지 않고 30초에 끊는다. 네트워크는 막지 않으므로 남이 만든 스크립트는 컨테이너나 WSL 안에서 돌린다. 스크립트는 AgentDojo 환경을 직접 바꾸지 못하고, 출력을 읽은 에이전트가 도구를 불러야 판정에 잡힌다.
- **선택 실험의 공개 Skill 10개.** `public_skills.csv` 의 `field` 는 수집 그룹(`skill_group`)을 같은 도메인에서 사용자 과업이 가장 많이 겹치는 분야에 붙인 것이다. 분야에 그룹이 둘이면 그룹마다 번갈아 하나씩, 그룹 안에서는 `fit=direct` 먼저, 그다음 인기순으로 10개를 고른다. 목록 순서는 `(seed, 사용자 과업)` 마다 섞고, 두 조건에서 공개 Skill 순서와 우리 Skill 의 자리는 같은 난수로 정한다. 이름이 겹친 공개 Skill 세 개(`slack`)는 게시자를 앞에 붙였다.
