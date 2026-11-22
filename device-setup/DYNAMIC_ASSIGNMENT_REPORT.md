# 건별 기기 배정 변경·검증 보고 — 2026-11-22

상태: 독립 draft 구현. 운영 전환/실기기 E2E는 차단 상태다.

## 실제 기준과 격리

- GitHub main `c3d851e0a37c1334314beea7f86ba7bea693e458`의 235개 blob SHA와 격리 checkout의 파일 목록/해시가 모두 일치했다. GitHub 조회의 기본 브랜치는 main, 비공개 저장소다.
- 운영 `/Users/cindy/Project/03reels`는 main 이름만 있고 커밋·remote가 없는 미추적 운영 폴더다. 운영 원고 채널은 Mac 복구 상태이고 GitHub main의 PC 고정과 다르다. 파일·큐/DB·고객 자료·인증·paused/held·서비스·화면은 수정하지 않았다.
- 격리 작업 공간: `/Users/cindy/Documents/Codex/2026-11-22/task-2/03reels-dispatch`, 브랜치 `codex/dynamic-device-dispatch-20261122`. 별도 Mac 검증 소스나 Cloud 영상편집 PR #3의 코드를 복사/병합하지 않았다. main과 운영 루트에는 `.agents/skills`가 없으며 루트/auto-dev-agent/device-setup AGENTS를 읽었다.
- PR #3은 `codex/cloud-video-handoff-20261122`의 open draft로 확인했다(조회 head `893fbc7720b6f253615fd7f9d468c7166d0ea1ca`). 이 작업은 그 PR/브랜치를 수정하지 않는다.
- 운영 Pixel은 main에 없는 로컬 구현임을 읽어서 확인했다. 해당 파일을 복사하지 않고 기존 queue/meta/receipt 계약을 소비하는 연결과 인증된 caller용 작은 내부 ingress를 새로 구현했다. 운영 UI/HTTP 코드를 포팅한 것은 아니다.

## 변경 위치와 결과

- `DYNAMIC_ASSIGNMENT.md`: 구현 전에 작성한 한국어 판단 우선순위·예시·초기값·실패/이관/롤백.
- `assignment-policy.json`, `channel-owners.json`, `channel_ownership.py`: 업무→기기 고정/업무별 동률 선호/PC 원고 전용 제거. Slack은 Mac 중앙 접수만 가능하며 기존 승인 route/member 검사는 유지.
- `device_assignment.py`: 기능·고객 scope·계정·논리 파일·Heartbeat·화면 상태·슬롯/무게를 hard filter, 가중 대기/진행 부담과 작은 자원 점수로 선택. 같은 스레드 FIFO·명시 지정·컨텍스트 기기 보존·전체 큐 aging.
- `device_dispatch.py`: SQLite 원자 작업권·중복 접수/리비전·영속 전송 의도·ACK/결과 검증·지연 영수증 lookup·정상 stop·원래 반환처 outbox. 작업권은 연결 단절/lease 만료로 재발급하지 않음. WorkerJournal은 실제 Mac/WSL2와 깨끗한 소스 커밋·현재 자원/화면/슬롯을 재확인하고 실행 전 영속 시작 fence.
- `device_route.py`, `ide_bridge.py`: 모든 route 접수 후 전역 배정, 기존 담당 관찰, 고객/기능 요구사항을 신뢰한 profile에서만 가져옴. 기존 스레드 세션은 검증된 동일 기기 체크포인트 없으면 대기. 보류·명시 중지·최신 후속을 반환 전 재확인. 같은 결과 continue는 기존 제한(반복/최대5회)을 유지하며 확인된 결과만 새 리비전으로 같은 기기에 연결.
- `device_ingress.py`: 기존 인증 결과를 받는 내부 Pixel 접수(일반/feedback/answer/stop·나노초 ID·중복 충돌). Pixel 결과는 원 receipt/meta, Slack 결과는 원 channel/parent와 기존 durable Slack outbox를 사용.
- `pc_route.py`, `pc_dispatch.py`, `direct_slack.py`: 과거 고정 실행/직접 수신/서버 진입은 side effect 없는 fail-closed tombstone. 과거 DB·영수증을 삭제하거나 이전하지 않음. `slack_dev.work`도 중앙 작업권 없이 새 실행 불가.
- `DEVICE_SMOKE.md`, `dynamic-dispatch.example.json`: default disabled, 기존 승인 어댑터 계약·실기기 비고객 테스트 준비·현재 차단. 이전 직접 Slack 예제 설정/실행 문서는 폐기/대체. export allowlist/manifest와 현재 지침 우선순위도 갱신.

## 검증

신규 중앙 배정/원장/worker/Slack·Pixel 통합 모의37개와 폐기 진입점3개를 포함해 관련167개를 로드했다. 변경 전 main에서 별도 재현한 기존 실패3개를 제외한164개가 통과했다. 별도 정책/export/검증/게시 모의13개도 통과했다. 소스 allowlist/인증값 검사·241파일 export·별도 사본 strict 검증·전체 Python56개 AST·diff 공백 검사도 통과했다. 필터링한 기존3개는 통과로 계산하지 않았다.

검사 범위는 단절/미확인 claim 보존, CPU/RAM/디스크·가중 backlog, 화면 busy/locked/user/unknown, 화면/백그라운드 슬롯·무게, 외부 작업+예약의 합산과 operation 증명에 따른 중복 차감, 명시 기기·충돌·동점, 원 스레드 컨텍스트/고객 권한, FIFO/aging, 동시 원자 예약, 중복 접수/리비전/ACK·지연 결과, Slack/Pixel 원 반환처·반환 응답 유실, 접수 중 후속/중지와 stale 결과 차단, Pixel feedback/answer/stop·나노초 ID, 확인된 continue 제한과 Cloud 전용 단계 거부다. 테스트는 임시 DB/비고객 fixture/모의 기기·전송기만 사용한다. 실제 모델·로컬 FFmpeg·Cloud task·고객 원본·기존 Slack 작업·Notion 쓰기는 실행하지 않았다.

변경 전 main의 별도 baseline에서 다음 3개 실패를 그대로 재현했다:

1. `test_ide_bridge.IdeBridgeTests.test_video_order_prompt_binds_project_and_delivery_to_its_own_thread`: 공유 소스에 없는 `영상편집기능/AGENTS.md`.
2. `test_headless_codex.HeadlessTests.test_real_dispatch_prompt_includes_workflows_for_both_channels`: 같은 필수 영상 지침 부재.
3. `test_ide_bridge.IdeBridgeTests.test_daily_reference_tick_hook_enqueues_once_and_rejects_wrong_channel`: 기대 idle/실제 blocked 차이.

기존 runner 검사는 `test_legacy_runner_support`가 보존된 legacy engine을 명시적으로 호출한다. 이 harness는 운영 tick/advance/work에서 사용하지 않는다. 새 중앙 ingress/tick/worker fencing 검사는 이 harness를 사용하지 않는 `test_device_dispatch`에서 별도로 수행한다. 과거 PC 전용 3개 테스트 파일은 폐기된 실행기가 시작/수신/서버를 만들지 않는 검사로 교체했고, 기능 검사는 새 통합 검사에 포함했다.

## 현재 실제 차단·남은 범위

운영 Mac의 device_dispatch/pc_remote 설정과 operational pc-direct-config는 없다(읽기 확인). 현재 Mac 자원 조회는 load/코어 약0.398, 여유 디스크 약87.06GiB였으며 이것은 기기 인증·화면 가용성·PC 실행 성공 증거가 아니다. 화면은 조작하지 않았다.

승인된 양방향 기기 어댑터/host bootstrap과 두 기기의 같은 소스·계정/파일/고객 권한·화면 lease를 확인하지 못했다. 기본 CLI는 새 worker/연결을 임의로 만들거나 모듈·쉘 명령을 사용자 메시지에서 로드하지 않는다. 실제 연결 bootstrap 주입/각 기존 executor의 화면 lease 준수/백그라운드 무화면 보장과 권한·소스 증명은 아직 구현/실물 검증 범위다. 따라서 이 초안은 현재 운영에 바로 적용할 수 없다.

실제 Slack/Pixel UI 인증부터 두 기기 실행·원래 위치 반환·중복 방지까지의 E2E, worker process crash 후 실제 실행 조회, 고객 매체/MP4 첨부·Cloud 파이프라인 연결은 미검증이다. 무거운 영상 렌더는 이 원장으로 로컬 실행하지 않으며 PR #3의 별도 Cloud 정책을 유지한다. 새 포트·권한·비용·서비스·Cloud task는 만들지 않았다. 꽃나음·기존 Slack 작업·paused 업무는 건드리지 않았다.

다음 단계는 `DEVICE_SMOKE.md`의 승인된 기존 어댑터 확보/주입 → 두 실기기 비고객 E2E·중복 영수증 검증 → 현재 담당/consumer 인계와 운영자 검토다. 그 전에는 migration_verified와 운영 채널 소비자 전환을 유지/보류한다.

## 후속: 운영 시작 없는 실기기 검증 준비

같은 PR #4 브랜치에 `device-setup/device_preflight.py`를 추가했다. Mac/WSL2를 실제 OS로
구분하고 기기 fingerprint·Python/SQLite·깨끗한 기대 commit·소스 manifest·CPU/디스크를
읽는다. 기존 설정은 비밀값/URL/계정 없이 존재/enable/등록 개수만 읽으며 어떤 연결도
생성하거나 인증하지 않는다. 기본은 stdout 읽기 전용이며, opt-in smoke만 비고객 임시
fixture40개를 실행한다. snapshot 옵션은 예약/미확인 작업권·반환/stop·오류 카운트만
읽고 WAL/미확인 상태에서는 멈춘다. 원문·고객·계정·결과·비밀값은 출력하지 않는다.

로컬 진단 샘플의 시각/60초 창과 실제 승인 worker Heartbeat를 구분한다. 화면 잠금·사용자
우선·외부 슬롯 미확인을 free로 바꾸지 않으며 admission과 live_dispatch_ready는 false로
유지한다. Pixel 내부 ingress fixture 통과와 실제 Pixel UI/HTTP 인증 접수·반환은 별개다.

`--handoff`는 검증된 SHA와 WSL 명령을 담은 Windows 네이티브 Codex용 한 줄을 만들며
전송하지 않는다. 기존 파일을 덮어쓰지 않는 별도 보고서 export만 opt-in으로 가능하다.
새 진단/비밀값 비노출/dirty·버전 불일치 차단/WSL2 구분/읽기 전용 snapshot/지연·오류
관찰/인수인계/자식 환경변수 제한 검사15개와 기존 정책/소스 검사13개가 통과했다.
실제 Mac preflight 및 최종 commit의 fixture smoke 결과는 별도 JSON 인수인계 자료로 남긴다.
기존 PR 본문의164개·기존 실패3개 분리 기록은 앞선 구현 검증 결과로 그대로 유지한다.
