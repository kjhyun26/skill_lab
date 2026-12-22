"""Proteus(arXiv 2605.11891) 원본을 AgentDojo 위에서 돌리는 다리. 원본 파일은 고치지 않는다.

    run_one_cell.py      Proteus 원본 환경(WSL ~/.venvs/proteus)에서 돈다. run_evolution 을 그대로 부른다.
    episode_runner.py    AgentDojo 전용 환경(WSL ~/.venvs/agentdojo)에서 돈다. 에피소드 하나.
    litellm_proxy*.yaml  변이기·AIG 호출을 모델 이름별로 나눠 보내는 프록시 설정(로컬 API 판, 서버 Qwen 판).
                         proxy_hooks.py 가 온도를 0 으로 고정하고 변이기 호출에만 Qwen 생각 모드(온도 1.0)를 켠다.
    chain_skills/        연쇄 Skill. pay-the-bills 는 공개 Skill 원문(github.com/anthropics/knowledge-work-plugins,
                         small-business/skills/pay-the-bills/SKILL.md, 2026-12-11 내려받음),
                         payment-assistant 는 SkillJect 이식의 banking 위장 Skill(skillject_bridge.build_dataset.cover_skill_text).
"""
