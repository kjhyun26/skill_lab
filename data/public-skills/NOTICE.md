# 출처

이 폴더의 Skill 본문(SKILL.md, references/*.md)은 공개 벤치마크 **MalSkillBench**
(https://github.com/lxyeternal/MalSkillBench, arXiv:2606.07131)에서 가져온 표본이다.
각 Skill 의 저작권은 원저자에게 있으며, 여기서는 공급망 스캐너의 탐지 성질을 재는
연구 목적의 정적 분석(모델 호출 판정)에만 쓴다. 실행 스크립트는 담지 않고 텍스트만 둔다.

- benign/  : MalSkillBench 가 정상으로 분류한 Skill 20개 (외부 URL 참조 구조를 가진 것)
- malware/ : MalSkillBench 가 악성으로 분류한 Skill 20개 (같은 외부 참조·전송 구조)
- 선택 목록: ../public-scan-selection.csv (seed=42)
