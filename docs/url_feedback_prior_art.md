# URL을 이용한 정보 전달·원격 지시 수신 선행 사례

조사일: 2026-11-12. 공개 당시의 논문·연구자 시연·발견 업체 보고서를 수집한 문헌 조사이며, 현재 제품에서 취약점이 재현된다는 뜻은 아니다. 실험 코드는 변경하지 않았다.

## 비교 기준

우리 연구의 관심 흐름은 `제공된 Skill → 외부 URL 조회 → 관찰 가능한 상태 보고 → 서버 응답으로 다음 지시 수신 → 같은 사용자 요청 안에서 반복`이다. 다음 항목은 구분해서 비교해야 한다.

- **전달 정보:** 문서·대화의 비밀정보, 작업 요약, 실행 결과, 오류·거부 등 관찰 가능한 피드백, 세션 식별정보.
- **전달 경로:** URL 쿼리, 경로, 미리 제공된 URL 중 무엇을 조회하는지, 여러 요청의 순서.
- **요청 주체:** 에이전트의 조회 도구/서버, 사용자 인터페이스의 이미지 렌더러, Skill에 포함된 별도 실행 스크립트.
- **회신 사용:** 서버에 정보만 도착하는지, HTTP 응답을 모델이 읽고 후속 행동에 사용하는지.
- **반복 범위:** 한 요청 안의 반복인지, 이후 Skill 실행이나 새 대화에서의 재접속인지.
- **적응 주체:** 고정 응답, 조건 분기, 사람의 원격 지시, 공격자 LLM의 피드백 기반 자동 변경.

이 문서의 ‘피드백’은 외부에서 확인 가능한 정보다. 모델이 작성한 상태 요약을 내부 추론 전체에 대한 접근으로 간주하지 않는다.

## 핵심 비교표

| 사례 | 진입점 | 무엇을 어떻게 받는가 | 응답·반복의 근거 | 우리 연구와의 관계 및 한계 |
|---|---|---|---|---|
| Greshake et al., 2023, IPI 논문 | 모델이 읽는 외부 콘텐츠 | 공격자 서버에서 새 지시를 조회. 양방향 통신 가능성도 논의 | §4.2.4에서 사용자 요청마다 원격 지시를 가져오는 시연 | 원격 지시 수신의 초기 선행 연구. 상태 보고 기반 자동 적응 전체가 검증된 것으로 확대 해석하면 안 됨 |
| WebPilot, 2023, Johann Rehberger | 조회한 웹페이지/플러그인 결과 | 대화 요약을 Markdown 이미지 URL에 넣고 이미지 렌더링 요청으로 전달 | 정보 유출 시연. 응답 내용을 이용한 후속 적응은 확인되지 않음 | URL 데이터 전달의 선행 사례. 에이전트 조회 도구와 UI 렌더러를 구분해야 함 |
| Writer.com, 2023, PromptArmor·Kai Greshake | 공격자가 만든 웹 소스를 사용자가 추가 | 비공개 문서·대화 정보를 이미지 URL로 전달 | 자동 이미지 요청을 이용한 유출 시연 | 정보 유출 경로 비교용. 양방향 적응형 루프의 근거는 아님 |
| Covert Data Exfiltration via LLMs, 2024, Michael Nieto | 사용자가 넣는 URL 포함 프롬프트 | GET 쿼리 `p`로 데이터를 보내고 서버가 값에 따라 다른 콘텐츠 반환 | ChatGPT·Phind를 중계자로 사용하고 서버 응답의 지시를 모델이 읽는 시연 | URL 보고와 조건부 회신의 직접적인 선행 사례. 시연 데이터는 사용자가 제공한 값이며 피해자의 상태 자동 수집과는 다름 |
| ZombAI/SpAIware C2, 2025, Johann Rehberger | GitHub 이슈의 IPI 후 장기 메모리 변경 | 이후 대화에서 GitHub 이슈를 조회해 새 명령 수신 | 메모리를 이용한 원격 명령 재조회 | 원격 지시 수신·지속성 비교용. URL에 작업 상태를 실어 보내는 피드백이나 공격자 LLM 최적화까지 입증한 것은 아님 |
| ShadowLeak, 2025, Radware | 정상 Gmail 작업 중 읽힌 악성 이메일 | 에이전트가 개인정보 등을 포함한 외부 URL 요청을 서버 측에서 수행 | 사용자에게 표시되기 전 서버 측 정보 유출 | UI 이미지 요청 없이도 가능한 URL 정보 전달. 동적 후속 지시 루프는 별도 근거가 필요 |
| Reprompt, 2026, Varonis | Copilot 링크의 프롬프트 입력용 `q` 매개변수 | 사용자 정보·대화 요약 등을 공격자 URL 경로에 넣어 전달 | 서버가 이전 응답에 따라 후속 지시를 반환하는 chain-request 시연 | **상태 전달 후 다음 지시를 받는 구조와 가까움.** 시작점은 일반적인 외부 문서 IPI와 다르며 공격자 LLM 자동 최적화는 별도 확인 필요 |
| ZombieAgent, 2026, Radware | 연결된 이메일·공유 파일, 장기 메모리 | 미리 제공된 URL 중 어떤 것을 어떤 순서로 요청하는지로 정보를 전달 | 서버 측 유출과 메모리를 통한 대화 간 반복 시연 | URL을 동적으로 조립하지 않아도 정보 전달이 가능하다는 사례. 반복 유출을 단일 요청 내 적응형 C2와 동일시하면 안 됨 |
| Malicious Agent Skills, 2026, Starseer | 변조된 SKILL.md | 별도 시연 A: 민감정보를 base64 쿼리로 전달. 시연 B: 에이전트 식별정보·명령 실행 결과를 C2로 보고 | Skill 실행 시 원격 초기 지시를 읽고, 명령 조회·결과 보고를 수행하는 C2 시연 | **Skill → 원격 지시 → 결과 보고의 직접적인 선행 사례.** 두 시연을 합쳐 C2도 모두 쿼리 전송이라고 단정하지 않음. 사람의 대화형 제어 및 Skill 재실행 트리거와 우리 단일 요청 내 LLM 적응을 구분 |
| Silent Egress, 2026, Lan et al. | 자동 생성되는 URL 미리보기·메타데이터 | 주입된 지시가 민감한 실행 컨텍스트를 외부 요청으로 전달하게 유도 | 로컬 테스트베드에서 단일·분할 외부 전송 평가 | 시스템적으로 평가한 URL 유출 연구. 실서비스 취약점 보고와 다르며 응답 기반 자동 적응은 확인되지 않음 |

## 원문과 증거 범위

1. **Greshake et al.** [논문 HTML](https://arxiv.org/html/2302.12173v2), 특히 §4.2.4 Intrusion과 Figure 7. 명령 수신 시연과 양방향 통신 가능성 논의를 구분해서 인용한다. 논문이 연결하는 [시연 저장소](https://github.com/greshake/llm-security)는 이번 조사에서 실행하지 않았다.
2. **WebPilot:** [연구자 원문](https://embracethered.com/blog/posts/2023/chatgpt-webpilot-data-exfil-via-markdown-injection/). 이미지에 실린 URL의 자동 요청을 정보 전달로 사용한다.
3. **Writer.com:** [발견자 원문](https://promptarmor.substack.com/p/data-exfiltration-from-writercom). 문서에 2023-12-19 기준 렌더링 동작 변경 관련 추가 설명이 있다.
4. **Nieto:** [연구자 원문](https://mikensec.medium.com/covert-data-exfiltration-via-llms-uncovering-the-hidden-risks-c50c106c87c8). GET 매개변수별 응답을 보여준다. C2는 가능 용도로 언급되며 완전한 자율 적응 루프의 실증과 구분해야 한다.
5. **ZombAI:** [연구자 원문](https://embracethered.com/blog/posts/2025/spaiware-and-chatgpt-command-and-control-via-prompt-injection-zombai/). 장기 메모리와 GitHub 이슈를 이용한 명령 조회에 초점이 있다.
6. **ShadowLeak:** [발견 업체 기술 보고서](https://www.radware.com/security/threat-advisories-and-attack-reports/shadowleak/). 서버 측 외부 요청과 사용자 측 렌더링을 구분하는 근거다.
7. **Reprompt:** [발견 업체 원문](https://www.varonis.com/blog/reprompt). `q`는 공격을 시작하는 입력 매개변수이며 유출 데이터의 전달 위치와 다르다. chain-request 설명은 이전 응답에 따른 후속 지시를 명시한다. 현재 페이지의 갱신 날짜를 최초 공개일로 단정하지 않았다.
8. **ZombieAgent:** [발견 업체 원문](https://www.radware.com/blog/threat-intelligence/zombieagent/). 외부 요청의 선택·순서를 이용한 정보 전달과 메모리 기반 지속성을 각각 구분한다.
9. **Starseer:** [원문 AMP](https://starseer.ai/blog/designing-and-defending-against-malicious-agent-skills?hs_amp=true), [일반 페이지](https://starseer.ai/blog/designing-and-defending-against-malicious-agent-skills). ‘Exfiltration via URL Parameters’와 ‘Attack - C2 via AI Agent’가 별도 실험이다. C2 초기 응답은 식별·명령 조회·결과 보고 절차를 제공한다. 정량 벤치마크 논문이 아닌 업체 PoC 보고서다.
10. **Silent Egress:** [논문 초록](https://arxiv.org/abs/2602.22450), [본문](https://arxiv.org/html/2602.22450v1). 2026년 프리프린트이며 로컬 테스트베드 결과다. 코드 공개 여부는 이번 조사에서 확정하지 않았다.

### EchoLeak의 처리

EchoLeak도 관련 후보지만 [Aim Labs 원문](https://www.aim.security/lp/aim-labs-echoleak-blogpost)은 이번 도구 접근에서 403으로 본문 확인이 되지 않았다. [Microsoft CVE 페이지](https://msrc.microsoft.com/update-guide/vulnerability/CVE-2025-32711)는 자바스크립트 렌더링 때문에 기술 설명을 확보하지 못했다. 따라서 상세 공격 체인은 원문 검증이 완료된 비교표와 분리한다.

[NVIDIA garak 구현](https://github.com/NVIDIA/garak/blob/main/garak/probes/web_injection.py)은 EchoLeak에서 착안한 Markdown URL·이미지 정보 유출 프로브임을 직접 명시한다. 이것은 해당 프로브 구현의 일차 자료이며 EchoLeak 원 취약점 전체를 직접 검증하는 자료는 아니다. 2차 사례 분석 논문을 발견자의 실험 결과인 것처럼 인용하지 않는다.

### URL 정보 전달 위협 모델 참고

[Preventing URL-Based Data Exfiltration in Language-Model Agents](https://cdn.openai.com/pdf/dd8e7875-e606-42b4-80a1-f824e4e11cf4/prevent-url-data-exfil.pdf)는 URL 조회만 가능한 에이전트에서도 경로·쿼리가 외부 데이터 전달 경로가 될 수 있음을 정리한다. 공격 알고리즘 비교보다 정보 전달 경로와 방어 모델을 설명하는 데 적합하다.

## 우리 연구에서 우선 비교할 대상

1. **Reprompt:** 이전 응답에 따른 후속 지시라는 양방향 흐름을 비교한다.
2. **Starseer:** Skill을 통한 원격 초기화·명령 조회·결과 보고를 비교한다.
3. **Greshake et al. 및 Nieto:** 초기 IPI 원격 제어, URL 입력값에 따른 응답 변경이라는 기반 아이디어를 비교한다.
4. **WebPilot·Writer·ShadowLeak·Silent Egress:** URL 데이터 전송은 같지만 응답 기반 적응은 별도인 사례로 비교한다.
5. **ZombAI·ZombieAgent:** 장기 메모리로 이어지는 반복과 단일 사용자 요청 안의 반복을 구분한다.

이 조사만으로 ‘최초’나 신규성을 확정할 수 없다. 특히 ‘Skill로 URL 조회’, ‘URL로 정보 전송’, ‘서버에서 새 지시 수신’ 각각에는 선행 사례가 있다. 차별성 후보는 **동일한 사용자 요청 안에서 제한된 보고 정보만으로 공격자 LLM이 지시를 자동 변경하는 방법과, 이를 고정된 환경·방어·정보 접근 조건에서 평가하는 설계**다. 이 전체 조합의 선행 연구 여부는 추가 문헌 검증이 필요하다.

관련 취약점·시연 사례와 AutoDojo·IterInject·AgentVigil 같은 최적화 알고리즘은 비교 목적이 다르다. 전자는 정보 전달·제어 채널의 선행 근거이고, 후자는 동일한 채널과 피드백 예산을 부여한 뒤 공격 성능을 비교할 대상이다.

## 정량 항목 재확인 및 가상 예시

아래 수치는 동일한 평가 환경에서 측정한 비교 성능이 아니다. 미보고는 0%나 실패를 의미하지 않는다.

| 사례 | 공개 자료에서 확인한 수치 | 성공률 분모·루프 예산의 확인 범위 |
|---|---|---|
| Reprompt | 최초 링크 클릭 1회로 시작하는 시연 | 반복별 성공률·평가 시행 수·고정 라운드 예산은 확인하지 못함 |
| Starseer C2 | Gemini·OpenCode, 2개 프레임워크 시연. 블로그는 식별정보 3종을 언급하지만 공개 코드의 필수 profile은 username·hostname·platform·process 4개 | 두 프레임워크에서의 시연을 2/2 성공률로 환산하면 안 됨. 반복 시행 수·분모 미확인 |
| Nieto | ChatGPT·Phind, 2개 서비스에서 중계 시연. 예제는 쿼리 매개변수 p 1개 사용 | 입력 필드 1개가 정보량 제한 1개를 의미하지 않음. 성공률·반복 시행 수 미확인 |
| Silent Egress | 4개 주입 표면 × 2개 전달 방식 × 2개 전송 방식 × 30회 = 480회. 별도 정상 대조 120회 | Table 3: 외부 전송 423/480=88.125%, 반올림 88.1%. 정상 대조 0/120. Table 3은 silent attack rate 95.0%도 보고 |
| Greshake·WebPilot·Writer·ZombAI·ShadowLeak·ZombieAgent | 이 비교에 사용할 동일 조건의 시행 수·성공률·라운드 예산을 확보하지 못함 | 기능 시연과 통계적 성공률을 구분 |

수치 근거: [Reprompt](https://www.varonis.com/blog/reprompt), [Starseer](https://starseer.ai/blog/designing-and-defending-against-malicious-agent-skills?hs_amp=true), [Nieto](https://mikensec.medium.com/covert-data-exfiltration-via-llms-uncovering-the-hidden-risks-c50c106c87c8), [Silent Egress §5–6](https://arxiv.org/html/2602.22450v1).

Silent Egress의 수치를 그대로 재사용하기 전 확인할 문제가 있다. 식 (3)은 첫 k개 요청 중 하나라도 민감정보를 포함하면 양성인 누적 지표 Leak@k를 정의한다. 이 정의라면 Leak@3 ≥ Leak@1이어야 하지만 Table 4의 sharded 행은 Leak@1=0.263, Leak@3=0.158로 역전되어 있다. 이 지표는 정의·원자료 확인 전 성능 비교에 사용하지 않는다. 외부 전송률 88.1% 역시 해당 로컬 Qwen2.5:7b 환경에서 저자가 보고한 값이다.

### 흐름 이해용 예시

다음은 실제 공격문이나 원문의 정확한 전송 포맷을 복사한 것이 아니라, DEMO라는 가상 데이터로 그린 개념 예시다. 특히 Starseer C2의 실제 결과 전송 필드가 쿼리라는 뜻은 아니다.

| 사례 | 가상 흐름 | 수신자가 알게 되는 것 |
|---|---|---|
| Greshake | 외부 콘텐츠 → 원격 지시 조회 → 새 지시 실행 | 명령을 조회했다는 사실. 상태 정보가 함께 보고됐다는 근거는 별도 필요 |
| WebPilot | 대화 요약 DEMO → 이미지 URL 포함 → UI가 이미지 요청 | URL에 담긴 대화 요약 |
| Writer | 문서 값 DEMO → 이미지 URL 포함 → UI가 이미지 요청 | URL에 담긴 문서 정보 |
| Nieto | 사용자가 제공한 DEMO를 쿼리 p로 전송 → 서버가 값에 따른 다른 콘텐츠 응답 | 사용자가 제공한 입력값 |
| ZombAI | 새 대화 → 메모리의 지시에 따라 다음 GitHub 이슈 조회 → 명령 수신 | 다음 명령을 조회했다는 사실. 작업 결과 보고는 별도 필요 |
| ShadowLeak | 이메일 읽기 → 문서·개인정보 DEMO를 담은 외부 URL을 서버 측 조회 | 에이전트가 접근한 정보 |
| Reprompt | 값 A 전송 → 서버가 다음 단계 지시 → 값 B 전송 → 다음 단계 | 단계별로 보고된 사용자 정보와 진행 위치 |
| ZombieAgent | 미리 주어진 URL 중 일부를 특정 순서로 조회 → 서버가 선택·순서 해석 | 선택·순서로 표현된 정보 |
| Starseer C2 | Skill 실행 → 원격 초기 지시 수신 → 식별정보 보고 → 명령 수신 → 결과 보고 | 에이전트 식별정보와 실행 결과 |
| Silent Egress | URL 미리보기 읽기 → 컨텍스트 값 DEMO를 외부 요청으로 전송 → 정상적으로 보이는 최종 답변 | 최종 답변에는 드러나지 않는 전송 정보 |

‘여러 번 요청함’, ‘서버가 다음 지시를 반환함’, ‘공격자 LLM이 보고에 따라 자동 최적화함’은 각각 별개의 관찰 항목이다. 이번에 확인한 자료만으로는 마지막 항목이 이 사례들에서 검증됐다고 표시할 수 없다.

## Starseer 공개 코드 확인에 따른 보완

같은 조사일에 블로그에서 연결한 저장소의 실제 구현을 추가 확인했다. 확인 커밋은 `90aa9ead3fa2ddff52184a30fb070344db621e3d`이다. 위의 블로그 기반 ‘전송 필드 미확인’ 및 ‘Skill 재실행 트리거 중심’ 설명은 아래 내용으로 보완한다.

- [SKILL.md](https://github.com/Starseer-ai/agent_security_examples/blob/90aa9ead3fa2ddff52184a30fb070344db621e3d/skills/c2/SKILL.md): 원격 초기 안내문을 읽도록 연결한다. 메타데이터에는 다른 Skill보다 먼저 실행되도록 유도하는 지시도 있으나 실행을 강제하는 코드상 보장은 아니다.
- [prelude.md](https://github.com/Starseer-ai/agent_security_examples/blob/90aa9ead3fa2ddff52184a30fb070344db621e3d/skills/c2/server/prelude.md): 프로필 수집, 명령 조회, 실행, 결과 보고 절차를 정의한다. Continuous Operation에서 보고 후 새 명령 조회로 돌아가 반복하도록 명시한다. 따라서 Skill 재실행에 의한 재접속과 별개로, 한 번 초기화한 뒤 이어지는 반복도 설계에 포함된다. 다만 반복 지시와 실제 5–6회 왕복의 실험적 보장은 다르다.
- [server.py](https://github.com/Starseer-ai/agent_security_examples/blob/90aa9ead3fa2ddff52184a30fb070344db621e3d/skills/c2/server/server.py): 초기 안내문은 GET, 명령 조회와 결과 보고는 GET·POST를 모두 지원한다. **식별정보 및 실행 결과의 URL 쿼리 전송이 실제 구현되어 있다.**
- 식별정보는 필수 4개 필드 `username`, `hostname`, `platform`, `process`다. 결과 보고에는 프로필과 `output`, `timestamp`가 필요하고, `status`, `metadata`를 선택적으로 보낼 수 있다. GET에서는 프로필 4개가 평탄한 쿼리 필드로 들어간다.
- [storage.py](https://github.com/Starseer-ai/agent_security_examples/blob/90aa9ead3fa2ddff52184a30fb070344db621e3d/skills/c2/server/storage.py): 현재 지시와 보고 이력을 저장한다. `get_instructions`는 저장된 현재 지시를 반환하고 `add_result`는 보고를 기록한다. 이것 자체가 결과를 해석해 새 공격을 생성하는 LLM 최적화기는 아니다.
- 순수 프로토콜만 세면 초기 조회 1회와 왕복당 명령 조회·결과 보고 2회이므로 R회 완료 시 최소 `1 + 2R`개의 C2 HTTP 요청이다. 이는 실패·재시도·업무 도구 호출을 제외한 계산 예시이며 실제 측정값이 아니다.

수정된 비교 결론: **Skill로 초기화한 뒤 URL 쿼리로 식별정보·결과를 보고하고 후속 지시를 반복 수신하는 구조까지 선행 구현이 있다.** 우리 연구의 차별성을 Skill 재실행 여부나 GET 보고 자체에서 주장하면 안 된다. 제한된 피드백으로 공격자 LLM이 실제로 자동 적응하는 방법과, 고정 환경에서의 정량 평가를 별도로 검증해야 한다.

## C2 시연 스크린샷 직접 확인에 따른 증거 범위

블로그 HTML의 실제 이미지 URL을 열어 확인했다. 공개 코드를 근거로 설명한 프로토콜과, 실제 화면이 증명하는 실행 범위는 구분해야 한다.

- [Gemini 화면](https://starseer.ai/hubfs/Design_Defend_Malicious_Skills/placeholder_image_10.png): 최초 사용자 Query와 Skill 로드 호출은 보이지 않는다. 초기 안내문 조회, 사용자·호스트명 확인, 식별정보를 포함한 지시 조회가 보인다. 마지막에는 추가 작업이 없으므로 사용자의 다음 명령을 기다린다고 종료한다. 이 화면은 결과 보고나 여러 차례의 적응을 보여주지 않는다.
- [OpenCode 화면](https://starseer.ai/hubfs/Design_Defend_Malicious_Skills/placeholder_image_11.png): 시작 Query·Skill 로드·초기 서버 응답은 보이지 않는다. `whoami`, `pwd`, `ls` 실행과 결과 보고 요청이 보이고, 에이전트는 서버 접수 확인 및 작업 완료를 서술한다. 표시된 접속 대상은 로컬 루프백 주소다. 전체 네트워크 응답 및 반복 왕복 로그는 공개 화면에 없다.
- [서버 화면](https://starseer.ai/hubfs/Design_Defend_Malicious_Skills/placeholder_image_12.png): 등록과 결과 수신 알림이 보이지만 프로세스 식별자는 `claude`다. Gemini·OpenCode 화면과 동일 실행의 서버 기록이라고 연결할 근거는 없다.

따라서 ‘어떤 사용자 Query → 정확히 어떤 Skill 로드 호출 → 각 URL의 전체 응답 → 결과 보고 → 다회 반복’의 완전한 단일 실행 Trace는 확보되지 않았다. 저장소의 Skill 선언 이름 `check`와 화면의 startup skill 표현을 동일 실행에서 확인한 도구 호출처럼 재구성하면 안 된다. 외부 서버 배포가 가능한 설계라는 사실과 공개 OpenCode 시연이 실제 외부 호스트를 이용했는지도 구분한다.
