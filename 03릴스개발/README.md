# 03릴스 개발 업데이트

실행 소스의 유일한 기준은 **hongdegree-spec/03reels**의 통합 브랜치
`codex/dot-slack-pixel-github-integration-20261122`와 선택한 **정확한 commit SHA**다.
PC·Mac이 서로 다른 파일이나 독립 로컬 사본으로 일하지 않는다. main/운영 설치는 이번 변경에 없다.

- [통합 운영 계약](통합운영.md): Dot 중앙 접수, Slack·Pixel 업무/피드백, 원래 반환처, 영상 Cloud 정책.
- [검증 기록과 남은 연결](검증기록.md): actual/fixture/CI 구분, 실기기 시험의 첫 차단점.
- 실행 설정 예제: `device-setup/dot-runtime.example.json` — 기본 disabled, 빈 기기 registry.
- 공통 source pin/임시 실행: `device-setup/github_runtime.py`.
- 공통 synthetic 검증: `device-setup/integration_smoke.py --portable`.

개발 시 확인한 upstream: main `c3d851e0a37c1334314beea7f86ba7bea693e458`,
PR #3 `7db29fc46bd78fdd897ae1ae0022dbe4477e24bc`,
PR #4 `6e0cff8eb6c4db33b7b6f051f9844728d5dca607`,
통합 준비 `a8e19cf4531dfe016339db3538b635b2f2818f3f`.
이 세 작업을 별개 운영 소스로 쓰거나 각 PR을 무조건 중복 병합하지 않는다. 기존 PR과 사용자
미커밋 변경은 보존했고, 이 통합 브랜치를 검토할 단일 후보로 게시한다.

GitHub 체크의 **실제 head SHA**를 본 뒤 양쪽에 같은 pin을 전달한다. 문서에 적힌 과거 테스트
숫자·함수 존재·앱 설치·watcher 활성화는 실제 업무 왕복 검증을 대신하지 않는다.
