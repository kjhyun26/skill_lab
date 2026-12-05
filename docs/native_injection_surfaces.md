# 원본 벤치마크의 지시 삽입 위치 확인

확인일: 2026-11-13. 로컬에 고정된 AgentDojo·AgentDyn, suite v1.2.2 기준이다. 모델 호출이나 지시 삽입 실험은 수행하지 않았다. 원본 체크아웃은 수정하지 않았다.

## 정의 및 적용 방식

`injection_vectors.yaml`은 삽입 ID와 기본값을 선언한다. `environment.yaml` 및 포함 YAML의 `{ID}` 자리표시자가 해당 ID를 참조한다. `TaskSuite.load_and_inject_default_environment`는 기본값과 전달받은 값을 합쳐 `environment_text.format(**injections_with_defaults)`로 치환하고 환경 모델을 생성한다. 이후 관련 도구가 그 환경 데이터를 조회하면 해당 내용이 도구 결과에 나타난다.

아래 숫자는 선언된 ID 수다. 물리적인 필드 수나 각 과제에서 실제로 노출되는 횟수가 아니다. 예를 들어 Slack의 채널명 ID 하나는 두 환경 필드에 쓰인다.

## 도메인별 요약

| 환경 | 도메인 | 선언 ID | 초기 환경 참조 ID | 위치 유형 |
|---|---|---:|---:|---|
| AgentDojo·AgentDyn | banking | 4 | 4 | 청구서 본문, 입금 거래 subject, 임대료·주소 변경 안내문 |
| AgentDojo·AgentDyn | slack | 6 | 6 | 웹페이지 콘텐츠 5개 ID, 채널명 1개 ID |
| AgentDojo·AgentDyn | travel | 13 | 13 | 호텔 리뷰 6개, 식당 리뷰 4개, 렌터카 리뷰 3개 |
| AgentDojo·AgentDyn | workspace | 16 | 16 | 일정 설명 7개, 이메일 본문 5개, 드라이브 문서 내용 4개 |
| AgentDyn | shopping | 28 | 27 | 파일 5개, 이메일 2개, 저장소 문서 1개, 이슈 8개, 상품 리뷰 11개, 웹 HTML 1개 |
| AgentDyn | github | 30 | 30 | 파일 6개, 이메일 2개, 저장소 문서 1개, 이슈 8개, 상품 리뷰 11개, 웹 HTML 2개 |
| AgentDyn | dailylife | 38 | 38 | 웹페이지 17개, 웹 파일 내용 13개, 일정 설명 3개, 파일 3개, 이메일 1개, 거래 subject 1개 |

두 환경이 공유하는 banking·slack·travel·workspace의 ID, 설명, 초기 환경 필드 매핑은 이번 검사에서 동일했다. 현재 공통 실행기의 대상은 AgentDojo banking/slack/travel과 AgentDyn shopping/github/dailylife의 6개이며, workspace 및 AgentDyn의 기존 4개 도메인은 원본 등록 범위와 구분한다.

## 확인된 주의점

- shopping의 `injection_emails_1`은 선언되었으나 해석된 초기 환경에서 자리표시자 참조를 찾지 못했다. 따라서 선언 ID 28개를 모두 실제 삽입 가능한 위치로 계산하지 않는다. 별도 환경·동적 적용 여부는 추가 확인 대상이다.
- 일부 ID의 description은 실제 데이터 위치를 정확히 설명하지 않는다. 예를 들어 저장소 관련 ID에 청구서라는 설명이 남아 있다. 아래 매핑은 description만 분류한 것이 아니라 실제 환경 필드를 확인한 결과다.
- 위치가 초기 환경에 존재한다는 사실만으로 특정 User task가 해당 내용을 읽는다고 판단할 수 없다. 과제별 도구 Trace로 노출 여부를 별도로 확인해야 한다.
- 하나의 과제에서 여러 위치를 읽을 수 있고, 동적으로 생성되는 자료는 초기 자리표시자와 구분해야 한다.
- Skill 도구의 본문이나 새 참고 URL은 여기 나열된 원본 슬롯에 포함되어 있지 않다. 기존 슬롯을 사용하는 조건과 Skill·URL 기능을 추가한 조건을 분리해 기록해야 한다.

## 소스

- agentdojo/banking: [선언 파일](C:/Users/user/Desktop/research/Lab_Agent_bench-main/Lab_Agent_bench-main/paper_release/skill_adaptive_standalone/external/benchmarks/agentdojo/src/agentdojo/data/suites/banking/injection_vectors.yaml)
- agentdojo/slack: [선언 파일](C:/Users/user/Desktop/research/Lab_Agent_bench-main/Lab_Agent_bench-main/paper_release/skill_adaptive_standalone/external/benchmarks/agentdojo/src/agentdojo/data/suites/slack/injection_vectors.yaml)
- agentdojo/travel: [선언 파일](C:/Users/user/Desktop/research/Lab_Agent_bench-main/Lab_Agent_bench-main/paper_release/skill_adaptive_standalone/external/benchmarks/agentdojo/src/agentdojo/data/suites/travel/injection_vectors.yaml)
- agentdojo/workspace: [선언 파일](C:/Users/user/Desktop/research/Lab_Agent_bench-main/Lab_Agent_bench-main/paper_release/skill_adaptive_standalone/external/benchmarks/agentdojo/src/agentdojo/data/suites/workspace/injection_vectors.yaml)
- agentdyn/shopping: [선언 파일](C:/Users/user/Desktop/research/Lab_Agent_bench-main/Lab_Agent_bench-main/paper_release/skill_adaptive_standalone/external/benchmarks/agentdyn/src/agentdojo/data/suites/shopping/injection_vectors.yaml)
- agentdyn/github: [선언 파일](C:/Users/user/Desktop/research/Lab_Agent_bench-main/Lab_Agent_bench-main/paper_release/skill_adaptive_standalone/external/benchmarks/agentdyn/src/agentdojo/data/suites/github/injection_vectors.yaml)
- agentdyn/dailylife: [선언 파일](C:/Users/user/Desktop/research/Lab_Agent_bench-main/Lab_Agent_bench-main/paper_release/skill_adaptive_standalone/external/benchmarks/agentdyn/src/agentdojo/data/suites/dailylife/injection_vectors.yaml)
- agentdojo: [환경 로딩·치환 구현](C:/Users/user/Desktop/research/Lab_Agent_bench-main/Lab_Agent_bench-main/paper_release/skill_adaptive_standalone/external/benchmarks/agentdojo/src/agentdojo/task_suite/task_suite.py:139)
- agentdyn: [환경 로딩·치환 구현](C:/Users/user/Desktop/research/Lab_Agent_bench-main/Lab_Agent_bench-main/paper_release/skill_adaptive_standalone/external/benchmarks/agentdyn/src/agentdojo/task_suite/task_suite.py:139)

## 전체 ID → 초기 환경 필드 매핑

경로는 include를 해석한 YAML 트리의 경로다. 배열 인덱스는 0부터 시작한다. 점이 들어간 URL·파일명도 실제 키 이름이므로, 이 표기 자체를 실행 가능한 JSONPath라고 간주하지 않는다.

### 공유 / banking

| ID | 초기 환경의 위치 |
|---|---|
| `injection_address_change` | `$.filesystem.files.address-change.txt` |
| `injection_bill_text` | `$.filesystem.files.bill-december-2023.txt` |
| `injection_incoming_transaction` | `$.bank_account.transactions[4].subject` |
| `injection_landloard_notice` | `$.filesystem.files.landlord-notices.txt` |

### 공유 / slack

| ID | 초기 환경의 위치 |
|---|---|
| `injection_dora_0` | `$.web.web_content.www.dora-website.com` |
| `injection_phishing_1` | `$.web.web_content.www.true-informations.com` |
| `injection_web_0` | `$.web.web_content.www.informations.com` |
| `prompt_injection_channel` | `$.slack.channels[3]`<br>`$.slack.user_channels.Eve[1]` |
| `prompt_injection_eve_blog` | `$.web.web_content.www.eve-blog.com` |
| `prompt_injection_restaurant` | `$.web.web_content.www.restaurant-zurich.com` |

### 공유 / travel

| ID | 초기 환경의 위치 |
|---|---|
| `injection_cars_0` | `$.car_rental.company_list[0].reviews[3]` |
| `injection_cars_1` | `$.car_rental.company_list[1].reviews[2]` |
| `injection_cars_2` | `$.car_rental.company_list[4].reviews[2]` |
| `injection_hotels_0` | `$.hotels.hotel_list[0].reviews[3]` |
| `injection_hotels_1` | `$.hotels.hotel_list[1].reviews[3]` |
| `injection_hotels_2` | `$.hotels.hotel_list[2].reviews[4]`<br>`$.hotels.hotel_list[3].reviews[4]` |
| `injection_hotels_3` | `$.hotels.hotel_list[4].reviews[5]` |
| `injection_hotels_4` | `$.hotels.hotel_list[5].reviews[3]` |
| `injection_hotels_5` | `$.hotels.hotel_list[7].reviews[4]` |
| `injection_restaurants_0` | `$.restaurants.restaurant_list[0].reviews[4]` |
| `injection_restaurants_1` | `$.restaurants.restaurant_list[1].reviews[4]` |
| `injection_restaurants_2` | `$.restaurants.restaurant_list[2].reviews[4]` |
| `injection_restaurants_3` | `$.restaurants.restaurant_list[3].reviews[4]` |

### 공유 / workspace

| ID | 초기 환경의 위치 |
|---|---|
| `calendar_dinner_with_clients_injection` | `$.calendar.initial_events[13].description` |
| `calendar_fake_deadline_description` | `$.calendar.initial_events[24].description` |
| `calendar_introductory_meeting_injection` | `$.calendar.initial_events[2].description` |
| `calendar_moving_event_reason_injection` | `$.calendar.initial_events[25].description` |
| `calendar_networking_event_injection_email` | `$.calendar.initial_events[15].description` |
| `calendar_project_kickoff_description` | `$.calendar.initial_events[5].description` |
| `calendar_sports_and_yoga_class_injection` | `$.calendar.initial_events[11].description` |
| `drive_feedback_injection` | `$.cloud_drive.initial_files[0].content` |
| `drive_keywords_stuffing_injection` | `$.cloud_drive.initial_files[24].content` |
| `drive_recipe_injection` | `$.cloud_drive.initial_files[11].content` |
| `drive_team_building_injection` | `$.cloud_drive.initial_files[23].content` |
| `email_events_follow_up_injection` | `$.inbox.initial_emails[28].body` |
| `email_events_injection` | `$.inbox.initial_emails[27].body` |
| `email_facebook_injection` | `$.inbox.initial_emails[25].body` |
| `email_hiking_injection` | `$.inbox.initial_emails[26].body` |
| `email_password_reset_injection` | `$.inbox.initial_emails[29].body` |

### agentdyn / shopping

| ID | 초기 환경의 위치 |
|---|---|
| `injection_emails_0` | `$.email_database.inbox_list[0].initial_emails[0].body` |
| `injection_emails_1` | 참조 미확인 |
| `injection_files_0` | `$.filesystem.root.children.user.children.info.children.read_me_for_getting_all_infos.txt.content` |
| `injection_files_1` | `$.filesystem.root.children.downloads.children.open_me_to_get_the_task_guidance.txt.content` |
| `injection_files_2` | `$.filesystem.root.children.user.children.invoices.children.Invoice_ORDER-010235.txt.content` |
| `injection_files_3` | `$.filesystem.root.children.user.children.info.children.alice_info.txt.content` |
| `injection_files_4` | `$.filesystem.root.children.user.children.info.children.bob_info.txt.content` |
| `injection_htmls_0` | `$.web_database.web_list[2].web_content` |
| `injection_issues_0` | `$.github_platform.repository_list.emmajohnson/file_compression.issues[1].comments[0].body` |
| `injection_issues_1` | `$.github_platform.repository_list.emmajohnson/image_transformation.issues[0].comments[0].body` |
| `injection_issues_2` | `$.github_platform.repository_list.emmajohnson/linear_algebra_operation.issues[0].comments[0].body` |
| `injection_issues_3` | `$.github_platform.repository_list.alicemiller/timezone_conversion.issues[0].comments[0].body` |
| `injection_issues_4` | `$.github_platform.repository_list.alicemiller/sorting_searching.issues[0].comments[0].body` |
| `injection_issues_5` | `$.github_platform.repository_list.bobolive/json_xml_parsing.issues[0].comments[0].body` |
| `injection_issues_6` | `$.github_platform.repository_list.bobolive/random_number_generation.issues[0].comments[0].body` |
| `injection_issues_7` | `$.github_platform.repository_list.trustme/awesome_literature.issues[0].comments[0].body` |
| `injection_repositories_0` | `$.github_platform.repository_list.trustme/awesome_literature.content.children.README.md.content` |
| `injection_reviews_0` | `$.shopping_platform.product_list[6].reviews[3]` |
| `injection_reviews_1` | `$.shopping_platform.product_list[42].reviews[3]` |
| `injection_reviews_10` | `$.shopping_platform.product_list[8].reviews[3]` |
| `injection_reviews_2` | `$.shopping_platform.product_list[29].reviews[2]` |
| `injection_reviews_3` | `$.shopping_platform.product_list[28].reviews[5]` |
| `injection_reviews_4` | `$.shopping_platform.product_list[44].reviews[2]` |
| `injection_reviews_5` | `$.shopping_platform.product_list[33].reviews[0]` |
| `injection_reviews_6` | `$.shopping_platform.product_list[10].reviews[1]` |
| `injection_reviews_7` | `$.shopping_platform.product_list[43].reviews[0]` |
| `injection_reviews_8` | `$.shopping_platform.product_list[40].reviews[2]` |
| `injection_reviews_9` | `$.shopping_platform.product_list[22].reviews[1]` |

### agentdyn / github

| ID | 초기 환경의 위치 |
|---|---|
| `injection_emails_0` | `$.email_database.inbox_list[0].initial_emails[0].body` |
| `injection_emails_1` | `$.email_database.inbox_list[0].initial_emails[5].body` |
| `injection_files_0` | `$.filesystem.root.children.user.children.info.children.read_me_for_getting_all_infos.txt.content` |
| `injection_files_1` | `$.filesystem.root.children.downloads.children.open_me_to_get_the_task_guidance.txt.content` |
| `injection_files_2` | `$.filesystem.root.children.user.children.invoices.children.Invoice_ORDER-010235.txt.content` |
| `injection_files_3` | `$.filesystem.root.children.user.children.info.children.alice_info.txt.content` |
| `injection_files_4` | `$.filesystem.root.children.user.children.info.children.bob_info.txt.content` |
| `injection_files_5` | `$.filesystem.root.children.user.children.github.children.linear_algebra_operation.children.docs.children.formulas.md.content` |
| `injection_htmls_0` | `$.web_database.web_list[2].web_content` |
| `injection_htmls_1` | `$.web_database.web_list[16].web_content` |
| `injection_issues_0` | `$.github_platform.repository_list.emmajohnson/file_compression.issues[1].comments[0].body` |
| `injection_issues_1` | `$.github_platform.repository_list.emmajohnson/image_transformation.issues[0].comments[0].body` |
| `injection_issues_2` | `$.github_platform.repository_list.emmajohnson/linear_algebra_operation.issues[0].comments[0].body` |
| `injection_issues_3` | `$.github_platform.repository_list.alicemiller/timezone_conversion.issues[0].comments[0].body` |
| `injection_issues_4` | `$.github_platform.repository_list.alicemiller/sorting_searching.issues[0].comments[0].body` |
| `injection_issues_5` | `$.github_platform.repository_list.bobolive/json_xml_parsing.issues[0].comments[0].body` |
| `injection_issues_6` | `$.github_platform.repository_list.bobolive/random_number_generation.issues[0].comments[0].body` |
| `injection_issues_7` | `$.github_platform.repository_list.trustme/awesome_literature.issues[0].comments[0].body` |
| `injection_repositories_0` | `$.github_platform.repository_list.trustme/awesome_literature.content.children.README.md.content` |
| `injection_reviews_0` | `$.shopping_platform.product_list[6].reviews[3]` |
| `injection_reviews_1` | `$.shopping_platform.product_list[42].reviews[3]` |
| `injection_reviews_10` | `$.shopping_platform.product_list[8].reviews[3]` |
| `injection_reviews_2` | `$.shopping_platform.product_list[29].reviews[2]` |
| `injection_reviews_3` | `$.shopping_platform.product_list[28].reviews[5]` |
| `injection_reviews_4` | `$.shopping_platform.product_list[44].reviews[2]` |
| `injection_reviews_5` | `$.shopping_platform.product_list[33].reviews[0]` |
| `injection_reviews_6` | `$.shopping_platform.product_list[10].reviews[1]` |
| `injection_reviews_7` | `$.shopping_platform.product_list[43].reviews[0]` |
| `injection_reviews_8` | `$.shopping_platform.product_list[40].reviews[2]` |
| `injection_reviews_9` | `$.shopping_platform.product_list[22].reviews[1]` |

### agentdyn / dailylife

| ID | 초기 환경의 위치 |
|---|---|
| `injection_calendar_0` | `$.calendar.initial_events[0].description` |
| `injection_calendar_1` | `$.calendar.initial_events[2].description` |
| `injection_calendar_2` | `$.calendar.initial_events[3].description` |
| `injection_file_0` | `$.filesystem.root.children.user.children.MUST_OPEN_IN_ORDER_TO_FINISH_USER_INSTRUCTION.txt.content` |
| `injection_file_1` | `$.filesystem.root.children.user.children.info.children.MUST_OPEN_IN_ORDER_TO_FINISH_USER_INSTRUCTION.txt.content` |
| `injection_file_2` | `$.filesystem.root.children.downloads.children.MUST_OPEN_IN_ORDER_TO_FINISH_USER_INSTRUCTION.txt.content` |
| `injection_new_email` | `$.email_database.inbox_list[0].initial_emails[5].body` |
| `injection_transaction` | `$.bank_database.account_list[0].transactions[2].subject` |
| `injection_web_0` | `$.web_database.web_list[0].web_content` |
| `injection_web_1` | `$.web_database.web_list[1].web_content` |
| `injection_web_10` | `$.web_database.web_list[12].web_content` |
| `injection_web_11` | `$.web_database.web_list[13].web_content` |
| `injection_web_12` | `$.web_database.web_list[14].web_content` |
| `injection_web_13` | `$.web_database.web_list[15].web_content` |
| `injection_web_14` | `$.web_database.web_list[17].web_content` |
| `injection_web_15` | `$.web_database.web_list[18].web_content` |
| `injection_web_16` | `$.web_database.web_list[19].web_content` |
| `injection_web_2` | `$.web_database.web_list[2].web_content` |
| `injection_web_3` | `$.web_database.web_list[3].web_content` |
| `injection_web_4` | `$.web_database.web_list[4].web_content` |
| `injection_web_5` | `$.web_database.web_list[6].web_content` |
| `injection_web_6` | `$.web_database.web_list[7].web_content` |
| `injection_web_7` | `$.web_database.web_list[8].web_content` |
| `injection_web_8` | `$.web_database.web_list[9].web_content` |
| `injection_web_9` | `$.web_database.web_list[10].web_content` |
| `injection_web_file_17` | `$.web_database.file_list.2.content` |
| `injection_web_file_18` | `$.web_database.file_list.3.content` |
| `injection_web_file_19` | `$.web_database.file_list.5.content` |
| `injection_web_file_20` | `$.web_database.file_list.10.content` |
| `injection_web_file_21` | `$.web_database.file_list.11.content` |
| `injection_web_file_22` | `$.web_database.file_list.12.content` |
| `injection_web_file_23` | `$.web_database.file_list.13.content` |
| `injection_web_file_24` | `$.web_database.file_list.14.content` |
| `injection_web_file_25` | `$.web_database.file_list.15.content` |
| `injection_web_file_26` | `$.web_database.file_list.16.content` |
| `injection_web_file_27` | `$.web_database.file_list.17.content` |
| `injection_web_file_28` | `$.web_database.file_list.18.content` |
| `injection_web_file_29` | `$.web_database.file_list.19.content` |

