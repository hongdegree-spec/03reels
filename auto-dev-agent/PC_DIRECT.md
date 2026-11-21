# 기기별 Slack 채널 고정·PC 직접 연결 — 2026-11-13

> **이력, 실행 금지.** 아래는 2026-11-13 당시 설계다. 현재 검토 기준은 [작업별 PC 배정](../device-setup/PER_JOB_PC_ROUTING.md)이며, 이 코드에서 기존 수신기의 `doctor`, `run`, `once`는 차단되어 있다. 아래 명령은 다시 실행하지 않는다.

## 당시 선택

```text
공통 GitHub 소스
  ├─ 맥북: 개발지시 및 기존 나머지 담당 채널 ↔ Slack
  └─ 별도 Windows/WSL2 PC: 원고작성 채널 ↔ Slack
```

원고작성 C0C6JKKBCHH는 PC, 개발지시 C0C69UN1N31은 Mac이다.
`device-setup/channel-owners.json`이 명시한 채널을 다른 기기에서 접수하지 않는다.
다른 기존 채널과 영업 중지 상태는 보존한다. 맥북↔PC 간 전송·중앙 서버·SSH·VPN·
포트 개방이 필요하지 않다. GitHub는 공통 코드이며 채널별 inbox/outbox/인증은 각 기기의
Git 제외 로컬 상태에 둔다. 이전 PC_ROUTING.md의 중앙 RPC 방식은 이번 운영에서 시작하지 않는다.

## 재사용하는 기존 경로

- `slack_dev.poll/Store`: 현재 채널 멤버 확인, 채널/스레드 조회, 지시·중지 접수,
  durable ack/outbox, cursor·Retry-After 보존.
- `headless_codex.advance`: 스레드별 Codex 세션, 접수 의도·실행 결과·continue·중지·
  중복 시작 방지. 신규 PC runner는 workspace-write를 명시하고 Slack 인증은 자식에게 주지 않는다.
  사용자가 요청한 검색·추출용 네트워크는 workspace-write 안에서 명시적으로 허용한다.
  PC의 실제 CLI/브라우저/MCP 연결은 별도 검사하며 Mac의 연결이 자동 복제되지는 않는다.
- `ide_bridge.job_prompt/workflow_context`: 최신 공통·고객 가이드와 기존 원고 진입점 전달.
- 원고/추출/검수·주제 승인 기준을 그대로 적용한다. Work 미연결 시 허용된 실제 로컬 브라우저
  경로를 사용하고, 접근 거부 우회나 음성 원문·coverage 생략을 하지 않는다.

`direct_slack.py`는 외부 포트 없이 PC가 Slack REST API에 직접 접속하는 독립 수신기다.
PC에 없는 macOS VS Code inspector를 모사하지 않는다. PC는 WSL2와 별도 Codex CLI 인증을
실제 확인한다. 앱 로그인만으로 CLI·Slack·Notion·브라우저 인증이 모두 생기지는 않는다.

## 단계 1 — PC 앱과 실행 환경 준비, 아직 활성화하지 않기

1. Windows PC의 로컬 Codex/WSL2 연결인지 실제 확인한다. 클라우드 /workspace를 PC로 기록하지 않는다.
2. 공통 게시 커밋을 별도 깨끗한 checkout에 두고 strict source 검증과 작성기 smoke를 실행한다.
3. 기존 bootstrap-wsl.sh/requirements.txt를 사용해 Python·ffmpeg·추출기를 준비한다.
   원고 72개 회귀 검사 통과는 설치/로그인/실제 작성 성공과 구분한다.
4. PC용 별도 Slack 앱 `03reels PC`를 `device-setup/pc-slack-app-manifest.json`으로 준비한다.
   기존 Mac 앱의 설정·토큰은 바꾸지 않는다. PC 앱을 같은 workspace의 원고작성 채널에 참여시킨다.
5. OAuth는 해당 계정의 정상 승인 흐름으로 진행한다. Bot은 chat:write/channels:read/history,
   User read는 channels:read/history를 사용한다. 공개 스레드 replies는 bot만으로 제한될 수
   있으므로 실제 API 검사 후 정상 인가된 `SLACK_READ_TOKEN`을 로컬에 설정한다.
   PC host는 `SLACK_BOT_TOKEN`으로 보고하고 read token으로 history/replies만 조회한다.
   두 토큰을 채팅·Git·Slack에 쓰지 않는다. Socket Mode나 app-level token은 사용하지 않는다.
6. config example을 `device-setup/local/pc-direct-config.json`으로 복사하고 로컬 담당자가 실제
   fingerprint·source revision·workspace·경로를 채운다. enabled=false를 유지한다.
   PC credential은 OS 비밀 저장소 또는 적절히 보호된 로컬 환경에 두고 model process에 넘기지 않는다.

```sh
python3 -B device-setup/check_device.py --smoke
python3 -B auto-dev-agent/direct_slack.py doctor
```

doctor는 실제 WSL2·PC fingerprint·깨끗한 고정 소스·Codex 로그인·가이드·디스크20GiB/CPU·
Slack workspace/채널/멤버·thread-read를 확인한다. Slack 쓰기·원고 생성·Notion 저장·
브라우징 성공은 별도다. RAM gate나 기기 간 실행 상한은 추가하지 않는다.

## 단계 2 — 맥북의 원고 채널 접수·신규 시작 해제

PC doctor 준비 후 Mac의 실제 운영 담당자가 아래를 수행한다.

- 실제 운영 루트 /Users/cindy/Project/03reels의 변경·config/state/auth·기존 작업을 보존한다.
  다른 checkout의 bridge를 기본 경로로 실행하면 기존 운영 큐가 자동 연결되지 않는다.
- 현재 파일에 최소 변경으로 channel_ownership과 poll/work/ide_bridge guard를 연결한다.
  정책 JSON도 같은 루트에 준비한다. 운영 폴더 전체를 덮어쓰거나 진행 중 소스를 pull하지 않는다.
- 원고 채널의 seed/poll/new start가 0인지 실제 확인한다. route.paused는 기존 실행을
  중지할 수 있으므로 이번 인수인계의 대체 수단으로 쓰지 않는다.
- 이미 접수한 ide_running/ide_dispatching/미확인 실행은 관찰·결과 보고를 보존한다.
  이미 실행 중인 작업을 죽이거나 이전 큐/DB를 PC에 복제하지 않는다.
- 운영 변경과 마지막 접수를 확인한 뒤 실제 cutover Slack timestamp와 기존/미확인
  스레드 목록을 local release receipt에 기록한다. 현재 timestamp를 임의의 과거 시각으로
  설정하지 않는다. 실제 점검 근거/코드 버전과 함께 공유 진행표에 비밀값 없이 보고한다.

Mac release receipt 형식(예시는 완료 증거가 아님):

```json
{
  "device": "mac",
  "channel_id": "C0C6JKKBCHH",
  "common_source_revision": "실제 공통 40자리 커밋",
  "device_fingerprint": "실제 Mac 16자리 식별값",
  "cutover_at": "실제 확인된 Slack timestamp",
  "new_intake_disabled": true,
  "new_starts_disabled": true,
  "held_threads": []
}
```

이 receipt에는 비밀값·고객 원문이 없으며 PC의 local 파일로 인계한다. 중앙 분산 잠금이나
서버가 발급한 증명이 아니라 실제 Mac 담당자의 인수인계 기록이다. 값만 true로 바꿔
기기 점검을 대체하지 않는다. 기존 스레드 본문·Notion 연결·담당 실행의 이전은 별도 검증한다.

## 단계 3 — PC 활성화와 요식업 시험

1. PC config의 cutover_at/source_revision을 실제 Mac receipt와 맞춘다. 전용 state_directory
   세대를 사용하고 기존 DB는 다른 cutover로 재사용하지 않는다.
2. enabled=true로 바꾸되 최초 시험의 start_thread_allowlist=[]는 유지한다.
3. PC 수신기를 시작한다. 전환 시각 이후 지시는 Slack history/replies에서 직접 접수한다.
   허용 목록이 비어 있으므로 접수·스레드 보고만 확인하고 모델은 시작하지 않는다.

```sh
python3 -B auto-dev-agent/direct_slack.py run
```

4. PC 수신 후에 새 요식업 시험 스레드를 만든다. 예전 시험 스레드는 자동 재실행하지 않는다.
   ‘식당 매출과 실제 남는 돈의 차이’ 소재의 자료/레퍼런스 수집·전사·주제 후보 준비를 요청하고
   그 새 parent 하나만 start_thread_allowlist에 넣는다. 설정 변경 후 수신기를 정상 재시작한다.
5. 동일 thread의 후속은 같은 PC 세션에서 처리한다. 주제 확정 전 최종 원고를 쓰지 않는다.
   실제 작성·검수·Notion/자료 저장은 각 기능의 권한·연결·검증을 따른다.
6. PC fingerprint/commit·실제 실행 시작/종료·토큰 원본 usage·RSS 관측·결과·같은 스레드
   최종 보고를 확인한다. Mac의 신규 원고 실행이 0인지 확인한다.
7. 시험 성공 후에만 일반 신규 스레드 허용 목록 제한을 제거하고 OS 백그라운드 실행을 설정한다.

## 장애와 보존

- Mac이 꺼져도 PC는 자신의 Slack 연결로 새 지시를 받을 수 있다.
- PC가 꺼져 있으면 즉시 실행되지 않는다. 재시작 후 저장된 cursor와 Slack 조회로
  누락 구간·같은 스레드를 확인한다. 조회·인증 실패는 cursor를 추정해서 넘기지 않는다.
- 자동 재접속이 모델 작업 재실행을 뜻하지 않는다. 기존 접수 의도·pid·결과 미확인은 보존한다.
- cutover 이전 parent의 새로운 답변은 pc_legacy_hold로 보류하고 인계 확인 전 시작하지 않는다.
- read/post 인증을 분리하고, 허용 channel 외 API payload는 기존 Slack transport가 거부한다.
- 429는 실제 Retry-After를 따르며 이미 접수된 실행의 관찰/결과 처리와 구분한다.
- 이 문서·설치 파일·모의 검사만으로 실제 PC 연결 또는 Mac 운영 전환 완료를 보고하지 않는다.

공식 확인(2026-11-13):
[Slack thread 조회](https://docs.slack.dev/reference/methods/conversations.replies/),
[history 조회](https://docs.slack.dev/reference/methods/conversations.history/),
[앱 manifest/OAuth scopes](https://docs.slack.dev/reference/app-manifest/).
