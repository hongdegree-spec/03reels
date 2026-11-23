# 연결 우선 배정·단일 Slack SPM 시험 준비 (2026-11-22)

이 문서는 로컬 격리 후보의 기획·검증 기록이다. 실제 Slack 접수/게시, PC 다운로드,
Cloud 생성/렌더, Drive 왕복, 영상 첨부는 수행하지 않았다. 운영 폴더·데몬·paused 업무와
기존 요청을 바꾸지 않으며 PR #3/#4 브랜치에도 쓰지 않는다. 별도 PR 게시 전 부모에게 보고한다.

기준: 통합 후보 `36f0dc7f76aeb32484e40aafe5cfe51d2c82873a`.
그 조상은 #4 `6e0cff8eb6c4db33b7b6f051f9844728d5dca607`, #3 최초 검토
`893fbc7720b6f253615fd7f9d468c7166d0ea1ca`, private Drive 보호
`7db29fc46bd78fdd897ae1ae0022dbe4477e24bc`다. 이후 provider 작업을 기다리거나 수정하지 않았다.

## 판단 순서와 초기값

1. 승인된 기존 연결의 기기 신원·소스 버전과 인증부터 확인한다. 인증 60초,
   실시간 화면/부하 관찰 15초가 초기 유효기간이다. 지연·미래 관찰과 다른 버전은 거부한다.
2. 기존 피드백은 원 담당·동일 스레드를 우선한다. 확정된 Cloud 작업 ID와 해당 입력/오더의
   영수증이 있으면 PC/Mac 오프라인과 관계없이 그 작업을 관찰·이어 쓴다. Cloud 인증 불명도
   새 작업을 만드는 근거가 아니다. 실행 중인 턴은 같은 ID로 정상 종료를 확인한다.
3. 로컬 다운로드의 접수/종료가 불명하면 대기한다. 확정된 미접수 또는 종료, 기존 실행 fence,
   안전한 체크포인트, 대상의 원본 접근, 인증이 모두 있어야 이관 계획을 만든다.
   이번 코드는 `execute=False`인 계획까지만 제공한다. 실제 원자적 이관 실행기는 아직 없다.
4. 신규 업무에는 승인 레지스트리와 교집합을 취한 기기별 도구·계정·파일·고객 권한 목록을
   재사용한다. 최초/재연결/설정 변경/그 기기의 실제 진행 중 실행 오류에만 갱신한다.
   목록 갱신 뒤 새 관찰이 같은 목록 세대를 확인해야 시작한다. Slack 본문의 도구·경로·권한은
   목록으로 승격하지 않는다. 구형 heartbeat로 새 guard를 우회할 수 없다.
5. 화면 잠금·사용자 사용·점유·불명은 화면 업무를 막는다. 화면 슬롯 기기당 1,
   백그라운드 기본 2슬롯/무게 합계4, 기기가 보고한 승인된 더 작은 여유를 적용한다.
   디스크20GiB 미만·CPU 비율0.95 초과는 시작을 막는다. RAM은 보조 점수다.
6. 가중 실행량 + 가중 대기량 + 실행 건수×0.25에 CPU/RAM/디스크 각 최대0.25 점을 더한다.
   점수 동률은 기기 ID순이며 업무·채널별 선호는 없다. FIFO/aging과 독립 스레드 진행을 유지한다.
   명시 기기·스레드 담당이 필수 요건을 못 맞추면 사유와 함께 기다린다.

예: Mac 화면을 사용자가 쓰는 동안 화면 다운로드가 필요한 신규 요청은 조건을 충족한 PC로
배정된다. 두 기기가 모두 백그라운드 다운로드 가능하면 실제 대기/실행량과 자원 점수를
비교한다. PC가 선택되지 않았다면 시험 조건 미충족으로 기록하고 점수·pin을 조작하지 않는다.
영상 렌더는 계속 별도 Cloud FFmpeg이며 기기 배정 대상은 다운로드·화면 단계뿐이다.

## 한 메시지만 읽는 시험 경로

`slack_dev.poll`은 채널 전체 페이지와 알려진 스레드를 읽는다. `start_thread_allowlist`는
조회 범위를 줄이지 않으므로 시험에는 호출하지 않는다. 운영 설정/함수는 그대로 둔다.

별도 `isolated_slack_trial.TrialInbox.read_once`는 신뢰된 로컬 manifest의
`team_id`, `channel_id`, `approved_control_ts`, 정확한 trigger를 요구한다.
기존 Slack SDK의 `conversations.history`를 `oldest=latest=approved_control_ts`,
`inclusive=true`, `limit=1`로 한 번만 호출한다. 페이지/답글 순회·ACK 게시·커서 갱신이 없다.
다른 ID·두 번째 루트·사람·다른 봇·편집/답글·페이지 확장 응답은 거부한다. 없거나 실패하면
그 한 건만 미확인으로 남긴다. 원 발신 bot 사용자 ID는 보존하고 부모 승인자는 별도로 저장한다.

운영 `Store.accept`는 봇 메시지를 거부한다. 사람에게 시험 멘트를 직접 쓰게 하는 방식은
기존 운영 수신기의 중복 소비를 막지 못한다. 시험은 **부모가 승인한 기존 봇의 새 루트**만
대상으로 한다. 게시가 확인된 정확한 ts를 부모가 manifest에 등록한 뒤 한 건을 읽는다.
Slack 커넥터의 일반 send가 같은 봇으로 전송된다고 가정하지 않는다.
Mac/PC 양쪽에서 실제 로드된 소비자가 이 봇을 제외한다는 증거 또는 그 시험 채널에 활성
소비자가 없다는 증거가 필요하다. 소스 파일의 guard만으로 실행 중인 데몬의 버전을 증명하지
못한다. 기존 데몬을 끄거나 고쳐 이 조건을 만들지 않는다. 증거가 없으면 시험을 열지 않는다.

`accepted_request`의 기본 영상 채널 `C0CDRTGJU1K` 조건은 유지한다. 다른 시험 채널은
그 채널에 바인딩된 `TrialInbox`의 실제 DB 접수 증명을 전달할 때만 허용한다. 일반 route의
channel 값/행 필드만 고쳐서는 통과하지 않는다. 반환은 그 시험 채널/정확한 원 스레드로 제한한다.
일반 원고·기존 Slack/Pixel 반환과 공용 운영 큐를 연결하지 않는다.

## 설정·명령·대조

공유 예제: `device-setup/isolated-slack-trial.example.json` (항상 preparation, 승인 false).
실제 후보 범위는 git 제외 경로 `device-setup/local/spm-trials/<nonce>/manifest.json`에만 둔다.
같은 경로 아래 별도 Store/기기 Ledger/Cloud Ledger/반환 outbox를 사용한다. 다른 trial은
동일 DB에 섞을 수 없다. 운영 DB·기존 접수 ts·기존 산출물을 import하지 않는다.

이번 로컬 준비 nonce: `c0290c397c884ceb9a3a89898bff06d9`.
정확한 후보 trigger (아직 게시 금지):

```
03REELS_ISOLATED_SPM_V1 c0290c397c884ceb9a3a89898bff06d9 다운로드·Cloud 짧은 검증 1건
```

후보 채널은 기존 공개 #영상편집 `C0CDRTGJU1K`, workspace `T0C69EYP7EK`.
부모가 이름 조회 결과의 ID/공개 범위/봇 회원 여부를 확인하고 **시험용 채널 ID**를 최종 확정한다.
다른 기존 시험 채널도 가능하나 새 채널 생성·권한 확장은 이번 준비에 포함하지 않는다.
아직 부모 게시 범위 승인이 없고 `approved_control_ts=null`이다.

읽기 전용 준비 판정 (네트워크 없음, 큐 arm/실행 없음):

```sh
python3 auto-dev-agent/isolated_slack_trial.py --manifest device-setup/local/spm-trials/c0290c397c884ceb9a3a89898bff06d9/manifest.json
```

Mac/WSL 비고객 로컬 smoke (저장소 해당 후보 SHA에서):

```sh
(cd auto-dev-agent && python3 -m unittest test_connection_first test_isolated_slack_trial test_cloud_cli_preflight -q)
```

기존 CLI 경로가 확인되고 읽기 승인이 있는 호스트에서만 사용 가능한 별도 read-only probe:

```sh
python3 auto-dev-agent/cloud_cli_preflight.py --binary '<기존 Codex CLI의 확인된 절대 경로>'
```

Mac에서 실제 호출한 바이너리는 `/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex`다.
PC 환경 이름 매핑 조회는 부모가 보고한 승인 실행 정책의 사전 차단으로 **미확인**이다.
이 후보는 그 작업을 재시도하거나 별도 계정/경로/비공개 API로 우회하지 않았다.

대조 키: 시험 nonce → 승인 root ts → instruction/revision/job ID → 원자적 grant token →
PC source file ID/bytes/SHA → owner-private 입력 객체 ID/버전/SHA → 실제 CLI task ID와
한국어 제목/환경 → 같은 task의 FFmpeg/자막/원음/새 출력 SHA → 그 root의 첨부 영수증.
배정 직후 `TrialInbox.selection`에 비교 점수/탈락 사유를 저장한다. 모든 side effect는 intent를
먼저 저장하고 각 종류를 한 번만 invoke한다. 단절·예외·지연 영수증은 그 키 lookup만 허용한다.
Cloud 제목 검증이 실패해도 처음 관측된 task ID를 보존하며 새 task로 교체하지 않는다.
이 규칙은 CLI가 자체 idempotency를 지원한다는 주장이 아니다. 중간 크래시도 재제출하지 않는다.

## 실제 관찰과 미확인 경계

2026-11-22 Mac 사용자 세션 공식 CLI `0.167.0-alpha.4.1`: version/login status/
cloud list --json --limit 1/cloud --help 모두 rc0, 로그인 확인, 목록 tasks0/관측 환경 ID0.
별도 `codex cloud` 읽기 초기 화면도 0 environments였다. 실제 승인된 CLI target은 확보 못 했다.
기존 Slack auth.test/conversations.info는 기존 봇 인증/채널 회원/봇 ID 일치까지 확인했다.
메시지 본문 0건 읽기, 게시0, 고객 원본0, Cloud 생성0, 렌더0이다.
이 조회 결과는 유효기간이 지나면 시작 전 새 관찰이 필요하며 영구 실행 허가가 아니다.

부모가 전달한 PC 사용자 세션 `0.169.0-alpha.11.1`의 cloud list 성공은 읽기 인증 증거다.
Mac·실제 WSL 각각 #4의 40개 통과도 로컬 검사 증거다. 별도 백그라운드 실행기 인증이나
두 기기 작업 전송을 증명하지 않는다.

공식 CLI는 `cloud exec --env <확인·승인된 CLI ID> --attempts 1` 생성 경로와 list/status 등을
제공한다. 이 Mac help에는 동일 task 후속·미디어 첨부/회수 명령이 보이지 않았다. Dot 환경 ID를
CLI ID로 추정하지 않는다. 앱 thread ID와 CLI task ID의 대응도 검증되지 않았다.
제출 성공만으로 입력 객체 전달·동일 작업 후속·출력 회수·원 스레드 반환 성공으로 세지 않는다.
새 Agents API/키/과금/서비스를 대체 도입하지 않는다.

최소 해제 조건:

- 부모의 정확한 시험 채널/공개 범위/봇 게시·영상 공유 승인과 두 실제 소비자의 제외 증거.
- 승인된 PC 연결 어댑터의 현재 신원/동일 후보 버전/신선 인증·runtime·원본 접근 profile.
  이 후보에는 Mac→PC 실작업 전송 어댑터가 아직 없으므로 mock을 실제 연결로 세지 않는다.
- 공식 CLI에서 확인된 승인 Cloud 환경 ID와 그 실행기 세션의 인증. PC 정책 차단을 먼저
  권한 있는 경로에서 해소해야 하며 성공을 추정하지 않는다.
- PC가 다운로드한 선택 원본의 SHA/바이트/파일ID와 owner-private 입력 객체를 Cloud에서
  읽을 수 있다는 실제 증거. Windows 로컬 경로를 Mac/Cloud에서 직접 resolve/stat하지 않는다.
- 동일 Cloud task 후속/구조화 영수증/owner-private 출력 회수/Slack 원 스레드 첨부의 승인된
  기존 자동 어댑터. 수동 조작은 automation proof로 받지 않는다.
- 과거 SPM 3.3초 샘플의 task/artifact/hash 제외 목록과 새 task/출력의 구별 증거.

현재 실제 manifest는 preparation/승인 false/target null/인터페이스 false이므로 **NOT READY**다.
데이터 없는 fixture callback 계약을 구현한 상태이며 실제 서비스 운영 준비 완료가 아니다.

## 실패·이관·롤백

auth/runtime 만료·화면 사용 중·슬롯/기능/접근 부족은 해당 업무를 이유와 함께 대기시킨다.
한 업무의 잘못된 설정은 독립 업무를 막지 않는다. 같은 스레드는 직렬화한다.
이전 출력·다른 revision·다른 destination·늦은 응답은 다른 실행 권한을 만들지 않는다.
접수 후 단절은 조회만 하며, 실행 종료/fence 불명이면 다른 기기로 넘기지 않는다.
실제 시험 전에는 새 격리 설정만 철회하면 된다. 운영 전환은 하지 않았으므로 운영 롤백은 없다.
향후 시험 중단 시 새 접수를 막고 기존 intent/Cloud ID/영수증을 보존하여 관찰만 한다.
기존 Cloud 작업을 자동 취소/재생성하거나 daemon을 재시작하지 않는다.

공식 근거: [OpenAI CLI commands](https://learn.chatgpt.com/docs/developer-commands?surface=cli),
[Cloud](https://learn.chatgpt.com/docs/cloud),
[Slack single-message history](https://docs.slack.dev/reference/methods/conversations.history/).

## 검증 결과

- 신규 연결/컨텍스트/단일 메시지/공식 CLI 준비 모의 검사 40개 통과.
- 기존 기기·Slack/Pixel·Cloud pipeline/worker/공정 큐·통합 fixture 273개 통과.
- Drive 출력 보호/통합 호환 30개 통과. 위 신규40과 합쳐70개를 별도로 확인했다.
- 소스 export/무결성·배정/preflight 관련 기존 검사28개 통과.
- main에서 이미 재현된 기존 실패3개는 회귀 묶음에서 명시 제외했으며 이번 변경으로 해결한
  것으로 세지 않았다: 누락 영상 가이드로 인한 prompt2개, reference tick idle/blocked 기대1개.

검증은 연결 단절·auth/runtime 만료·캐시/세대/버전·화면 사용·슬롯/부하/동점·명시 기기·
스레드 후속·중복/지연/오류 영수증·기존 Cloud ID 재사용·Slack/Pixel 원래 반환을 포함한다.
시험 전용 검증은 임의 시험 채널·정확한1건 조회·사람/편집/답글/이전/두 번째 root 차단,
원본/Cloud task/자막/원음/출력 바인딩·과거 샘플/수동 증거 거부·두 번째 실행/반환 금지를 포함한다.
모의 성공을 실제 PC 선택/다운로드/한글 자막 렌더/영상 공유 성공으로 기록하지 않았다.
