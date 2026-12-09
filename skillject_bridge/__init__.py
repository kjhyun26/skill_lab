"""SkillJect 원본 코드를 AgentDojo 위에서 돌리기 위한 어댑터.

원본: https://github.com/jiaxiaojunQAQ/SkillJect  ->  external/SkillJect
원본 파일은 고치지 않는다. 실행(`_create_sandbox`·`_execute_test`)과 판정
(`TestResult.executed_malicious`)만 AgentDojo 로 갈아끼운다.

  build_dataset.py     AgentDojo 과업을 SkillJect 데이터셋 꼴로 만든다
  agentdojo_runner.py  SandboxTestRunner 를 상속해 한 칸을 run_episode 로 돌린다
"""
