## 2026-11-22 건별 기기 배정 — 격리 초안, 운영 전환 전

최신 사용자 지시에 따라 원고→PC·개발→Mac 및 기기별 직접 Slack 접수를 제거한다.
맥북이 Slack/Pixel을 중앙 접수하고 승인된 기능·고객 권한·계정·파일·Heartbeat·화면·
슬롯/가중 부담으로 건별 배정한다. 명시 기기·기존 스레드 컨텍스트를 보존하며 필수
요건 불충족/접수 미확인은 사유와 함께 기다린다. 연결 단절은 재실행 권한이 아니다.
무거운 영상 렌더는 기존 별도 Cloud FFmpeg 정책이며 여기서는 원본 다운로드/화면만 배정한다.

이 절의 배정 기준이 아래 과거 채널 고정·원고 전용·업무별 동률 선호 설명을 대체한다.
업무 분류·승인 발신자/채널·고객 기능·주제/게시 승인·영업/스레드 보류와 원래 반환처는 유지한다.
두 실기기 E2E/중복 방지와 기존 소비자·담당권 인계를 검증하기 전 운영에 설치하지 않는다.
기존 실행은 원 담당에서 관찰하며 이 소스로 운영 폴더/DB를 덮어쓰지 않는다.

기획·실패/이관/롤백: [건별 배정 설계](../device-setup/DYNAMIC_ASSIGNMENT.md).

과거 결정/기능 기록:

# 03reels Auto-Dev Agent

## 2026-11-11 대화 생성 응답 대기 격리·스레드 보류

VS Code 전용 대화 생성 응답이 없으면 기존 생성 의도를 보존하고 같은 스레드를 재생성하지 않는다. FIFO는 `waiting_for_conversation_receipt`와 대상 지시·사유를 `thread_waits`에 기록하며 다른 독립 스레드 배정을 계속한다. 응답 파일이 뒤늦게 도착하면 원래 연결을 재사용한다.

route의 `held_threads`는 `{ "Slack 부모 timestamp": "명시적 보류 사유" }` 형식이다. 해당 부모의 원 지시·후속 지시를 큐에 보존하면서 새 실행과 자원 대기 안내 대상에서 제외한다. 이미 접수된 실행을 종료하는 설정은 아니다. 명시적 재개 지시가 오면 해당 키를 제거한다. 2026-11-11 사용자 지시로 짜이 부모 `1794357321.532379`를 보류하고 생리 소재 요청부터 진행한다.

## 2026-11-09 최신 적용 — 실행 수·RAM 대기 해제와 원고 우선

Slack 전역(`claude/codex/vscode.parallel`)·채널별(`native_parallel`) 실행 제한은 `null`로 명시적 무제한을 지원한다. 생략하면 기존 기본값을 유지하고 0/음수/문자열/불리언은 거부한다. 운영 배정은 **원고작성200 → 개발지시100 → 나머지 활성 채널0**이다. 같은 채널의 앞선 대화가 로딩 중이어도 독립 스레드를 배정하며, 같은 스레드의 동시 쓰기와 접수 미확인 재실행은 막는다.

`codex.memory_gate: false`는 메모리압박 조회 자체를 생략한다. RAM/스왑을 기다리지 않으며 기존 디스크20GiB·CPU 검사는 유지한다. VS Code Codex의 1차 판단·기존 담당 실행/continue·영업 pause는 보존한다. 설정과 Python 파일은 다음 정상10초 주기에 다시 읽으므로 서비스/작업 재시작이나 운영 DB 직접 수정이 필요 없다.

브라우징은 `browsing.provider: chatgpt_work_cloud`, `local_fallback: false`와 [WORK_BROWSER.md](WORK_BROWSER.md)를 새 지시·후속·continue 입력에 전달한다. 실제 Work 결과를 기존 원문/수집/작성 검증기에 인계한다. **현재 호출 가능한 Work 원격 브라우저 연결은 미확인이고 자동 실행 어댑터는 없다.** 정책/입력 전달과 실제 원격 브라우징 성공을 구분한다. 연결이 필요한 단계만 미실행으로 기록하고 독립 작업은 계속한다. 로컬 Chrome/일반 웹검색으로 Work 실행 결과를 대체하지 않는다. RAM 비교는 작업 시작 조건이 아니다.

관련 검사: `python3 -B -m unittest test_vscode_primary test_headless_codex test_ide_bridge test_workflow_context test_queue_wait_reports test_claude_runner -q` (auto-dev-agent에서 실행). 실제 운영 관찰은 [시험 기록](SLACK_DEV_TEST_REPORT.md)의 최신 항목을 따른다. 아래 과거 전체1개·동등 우선·pressure 시작 조건은 이 최신 결정으로 대체됐다.

## 2026-11-09 Work 브라우저 전환 점검

[클라우드 계획의 직접 연결 점검](CLOUD_WINDOWS_PLAN.md)에 공식 지원 범위·현재 도구 연결 부재·로컬 수집/편집 의존성과 단일 RAM 표본을 기록했다. 현재 Slack CLI에서 Work 클라우드 브라우저 호출과 실제 RAM 감소를 모두 확인하지 못해 전체 전환은 적용하지 않았다. 공식 문서 조회/웹 검색을 클라우드 브라우저 접속 성공으로 기록하지 않는다. 운영 설정·기존 실행·로그인·사용자 탭은 보존했다. 다음 단계는 호출 가능한 Work 클라우드 브라우저 환경 연결 후 실제 수집 호환성과 동일 입력 RAM 비교다.

## 2026-11-09 클라우드·윈도우 연결 전 준비

[이전·작업 분담 계획](CLOUD_WINDOWS_PLAN.md)에 현재 macOS 의존성, 기존 원문/작성 가이드 유지, 단일 Slack 접수·담당권·인계 자료·연결 후 비교 기준을 정리했다. 사용자는 실행 환경이 아직 없어 연결 전 준비를 선택했다. 원격 배정/브라우저 연결은 미구현이며 현재 운영 경로·슬롯·중지 정책을 바꾸지 않았다.

새 headless 작업은 `execution-metrics.json`에 호스트 tick의 PID 트리 표본 RSS와 종료 시 CLI 사용량을 남긴다. 기존 Chrome/Ollama·다른 도구 토큰·실제 청구액은 포함을 보장하지 않으며, 미확인은 null/부분 상태다. 과거 실행 manifest는 소급 변경하지 않고 측정 실패로 재실행하지 않는다. 명시적 로그 확인은 `python3 -B auto-dev-agent/execution_metrics.py --events /작업/events.jsonl`을 사용한다. 고객 작업 RAM/토큰 절감률은 아직 미측정이다. 관련107개 로컬 검사 통과; 자세한 범위는 계획과 시험 보고서에 기록했다.

## 2026-11-08 기존 기능·가이드 입력 연결

`workflow_context.py`가 공통 `job_prompt` 경로에서 매번 최신 루트 AGENTS·[기능 실행 기준](WORKFLOW_ROUTING.md)과 관련 원고/영상 지침 원문을 넣는다. 원고는 pipeline·작성기·단계별 가이드·prepare/plan/verify, 영상은 editor CLI·SLACK_COMMANDS·EDIT_GUIDE·고객 스타일·guide_check로 연결한다. 개발지시 등 다른 채널도 현재 지시와 같은 스레드 선행 지시/원고 연결에 따라 해당 지침을 받는다. 키워드는 참고 지침만 고르며 제작·전달 권한을 추가하지 않는다.

새 지시·후속·continue마다 다시 읽으며 누락·빈 파일·인코딩 오류는 모델 시작 전에 차단한다. 검증은 `test_workflow_context`, `test_ide_bridge`, `test_headless_codex`의 로컬 검사로 확인한다. 이는 최신 입력/실행 경로 연결 검증이며 실제 원고 품질·영상 렌더·Notion/Slack/Drive 운영 왕복의 보증은 아니다. 이미 실행 중인 모델 입력을 소급 교체하거나 프로세스를 재시작하지 않는다.

2026-11-08 검증: 위 3개 모듈 92개 로컬 검사 통과, 변경 Python 5개 구문 검사 통과. 실제 모델 대신 임시 가짜 CLI로 입력 파일 생성·세션 이어쓰기·원래 스레드 전달을 검사했다. SQLite 연결 정리 ResourceWarning 9건이 출력됐으며 검사 실패는 없었다. 메모리압박 정상·디스크 72.9GiB·CPU 부하 기준 이내에서 가벼운 검사만 실행했다. 실제 모델 추가 실행·영상처리·운영 큐/DB/인증 변경은 하지 않았다.

## 2026-11-08 대기 원인 보고

Codex CLI 경로는 각 tick의 작업 상태 처리가 끝난 뒤 대기 요청을 확인해 원래 Slack 스레드에 보고한다. 전체 실행 자리를 사용하는 선행 작업은 채널·짧은 작업명·스레드 링크로 표시한다. 같은 스레드의 실행/접수 미확인·이전 결과 확인, 채널 내 선행 접수, 자원 조건 대기를 구분하며 기존 배정 우선순위와 실행 수 제한은 유지한다.

`queue_wait_reports.py`는 inbox의 작업 메타데이터만 읽고 모델 대화 이력을 읽지 않는다. 같은 대기 원인은 반복 전송하지 않고 선행 작업이나 원인이 바뀌면 새 보고를 남긴다. 전송 실패는 같은 outbox 키로 확인하며 일시 중단 채널·접수 미확인 요청은 새 대기 보고 대상에서 제외한다. 검사: `python3 -B -m unittest test_queue_wait_reports test_headless_codex test_ide_bridge -q` (로컬 모의 검증).

## 2026-11-06 사용자 결정 — 스레드별 대화와 선행 요청 우선

모든 연결 채널은 Slack 스레드별 전용 대화를 사용하고 같은 스레드의 후속 지시만 재사용한다. 채널 내 새 실행은 스레드 최초 요청 시각(parent timestamp), 같은 스레드 안에서는 지시 시각 순으로 배정한다. 과거 수동 우선순위와 이용혁 전용 실행 제한은 해제한다. 같은 스레드에서는 한 번에 하나만 실행해 동시 편집을 막는다. 다른 스레드의 기존 작업 때문에 채널 전체를 기다리게 하지 않고 빈 실행 자리에 선행 스레드부터 배정한다(네이티브 Codex 채널당 최대 2개, Claude는 기존 전체 실행 상한 유지). 실행 중인 작업과 기존 manifest 담당 대화는 보존한다. 차단된 스레드는 중복 실행하지 않고 독립적인 다음 스레드를 진행한다. 새 탭 로딩 대기는 앞선 스레드부터 재확인한다. 원래 스레드 보고 및 원고 세부 주제 확정·게시·배포·커밋·푸시·업무DB 완료 경계는 유지한다.


This worker is scoped to the existing `script-extractor` Notion task only. When its Notion status is `진행 중`, it runs one bounded Copilot CLI autopilot cycle, runs the feature's tests independently, repairs one test failure at most once, and records a dated four-line summary. It changes the task status to `검토요청` only when the feature is review-ready or automation is blocked. It never marks work complete, commits, pushes, or deploys.

## One-time setup

Requirements: macOS, Node.js 22+, an active GitHub Copilot subscription, and a Notion internal integration shared with the `script-extractor` page.

```sh
cd /Users/cindy/Project/03reels/auto-dev-agent
npm install
./node_modules/.bin/copilot login
```

Store the Notion integration token in macOS Keychain Access as a generic password:

- Service: `com.cindy.03reels.auto-dev.notion`
- Account: your macOS username
- Password: the integration token

Do not put the token in source, `config.json`, or the LaunchAgent plist. The worker reads it from this Keychain item, or from `NOTION_TOKEN` when run manually.

After signing into Copilot and adding the Notion Keychain item, install the scheduled worker:

```sh
./install_agent.sh
```

The LaunchAgent starts on login and checks the single configured feature every 30 minutes. The Mac must be awake and online. To run one cycle manually:

```sh
./.venv/bin/python auto_dev_agent.py --once
```

The agent prompt, scope, testing rules, token budget, and safety constraints are in [AGENT_RULES.md](AGENT_RULES.md). The fixed Notion page ID and conservative limits are in [config.json](config.json). No other Notion task or feature folder is read or modified.

If no GitHub Copilot CLI authentication or Notion Keychain item exists, the worker records the setup blocker locally and stops; it does not ask for secrets in chat.

## Slack bridge: Claude 지휘 · Codex 실행

`ide_bridge.py`(LaunchAgent `com.cindy.03reels.ide-slack-bridge`, 10초 주기)가 Slack 4개 채널을 조회한다. `orchestrator: claude` route는 지시마다 헤드리스 Claude Code를 실행하고, Claude는 `codex_task.py`로 Codex에게 일을 시킨 뒤 검수해 결과 JSON을 남긴다. 브리지는 그 결과를 짧은 고정 형식으로 같은 Slack 스레드에 보고한다. VS Code가 닫혀 있어도 동작한다(Codex VS Code 대체 경로만 VS Code 필요).

- 설정: `ide-bridge-config.json`의 `claude`(model·effort·max_seconds)와 `codex`(model·effort). 실행 파일은 VS Code 확장의 최신 버전을 자동으로 찾는다.
- 사용자가 직접 연 VS Code 대화를 특정 Slack 스레드에 연결하도록 명시한 경우, 해당 route의 `native_thread_bindings`에 Slack parent를 키로 `thread_id`, 실제 절대 `cwd`, `authorization`을 설정한다. 이후 새 지시는 Claude 대신 그 Codex 대화로 전달하고 결과는 원래 Slack 스레드로 보고한다. 기존 실행과 그 이어하기는 기존 manifest 대화를 유지한다. 연결은 기존 큐/DB를 직접 수정하지 않으며, 다른 작업폴더도 정확히 지정된 VS Code 대화만 허용한다. 대상 대화가 작업 중이면 새 실행은 기다린다. 연결 전 수동 대화의 완료 결과는 연결 응답에 요약하며 과거 메시지를 자동 재전송하지 않는다.
- 기록: `ide-bridge-state/<채널>/claude-jobs/<지시>/` — `prompt.md`, Claude 출력(`claude.json`, 비용·턴 수), Codex 로그(`codex-n.jsonl/.txt`).
- 되돌리기: route에서 `orchestrator`를 지우면 기존 Codex VS Code 대화 경로로 돌아간다.
- 점검: `python3 -B ide_bridge.py status`, 테스트 `python3 -B -m unittest test_claude_runner test_ide_bridge`.
- 명시적으로 종료를 요청받은 정체 실행은 `bridge_recovery.py --stop-only --authorization '요청 출처와 종료 범위' --instruction <지시시각>`으로 처리한다. 기존 VS Code 서버에서 대상이 실제 실행 중이고 30분 이상 기록이 멈췄으면 해당 turn만 중단하고 종료 이벤트를 기다린다. 이미 idle인데 종료 이벤트·결과파일이 없는 실행은 조회 전후 기록이 같은지 확인해 이력과 실행 manifest를 보존한 채 호스트가 취소 처리한다. 응답 미확인·새 기록·미처리 종료 이벤트와 결과는 보존하며 재대기열 등록·원고 완료 전환은 하지 않는다. 자동 예약에 사용하지 않는다.

## 2026-11-07 Codex 기본 실행 / 저메모리 운영

5개 route의 `orchestrator: codex_headless`는 `headless_codex.py`로 새 Slack 스레드마다 Codex CLI 세션을 만들고 같은 스레드 후속은 `exec resume`한다. Codex 데스크톱 번들 CLI를 우선 사용하며 VS Code UI/IPC 없이 실행한다. 데스크톱 채팅 탭을 자동 생성하는 방식은 아니다. 기존 native/Claude 실행과 이어하기는 원래 담당 경로에서 마친다. `native_thread_bindings`의 cwd는 유지하되 새 작업을 VS Code로 보내지는 않는다.

`codex.parallel: 1`은 채널 전체의 새 실행 수를 제한한다. 이행 중 기존 실행은 원래 경로에서 보존하며 새 Codex 슬롯과 분리한다. 같은 스레드의 실행/접수 미확인은 후속을 차단한다. 기존 실행 등록이 남으면 새 Codex에 명시해 상태확인·사용자응답·복구는 처리하되 새로운 무거운 로컬 작업을 보류한다. 오래된 접수 기록 때문에 모든 채널의 제어 지시까지 멎는 상황을 막는다. 매 시작 전 sysctl 메모리압박=1, 디스크여유≥20GiB, load≤코어수×0.8 조건을 검사하며 실패하면 `waiting_for_resources`로 보류한다. 오래 남은 스왑만으로 영구차단하거나 스왑을 삭제하지 않는다. 작업중에는 CODEX_ORCHESTRATOR.md의 자원 검사·자신의 검증탭/서버 정리 지침을 적용한다. 사용자 탭/서버와 실행중 업무는 자동 종료하지 않는다.

선택적 Claude 검토: `python3 auto-dev-agent/claude_consult.py --timeout 180 < brief.md`. 기본 Read/Grep/Glob만 사용하며 MCP는 비활성, 최대3턴·최대300초. 로그인/사용한도/응답형식/시간초과 실패는 ok=false로 반환하며 Codex가 직접 판단한다.

검증: `python3 -B -m unittest test_headless_codex test_claude_runner test_ide_bridge test_codex_task -q`. 실제 모델호출/Slack회신 검증은 모의 검사와 별도로 기록한다.

## 2026-11-09 VS Code Codex 1차 판단

새 지시는 `orchestrator: codex`와 `vscode.enabled`로 VS Code 확장의 기존 app-server에 보낸다. `vscode.generation`별 Slack 부모→전용 대화/생성 영수증을 분리해 과거 수동 앱 연결을 덮어쓰거나 현재 앱 대화에 중복 제출하지 않는다. 과거 완료 결과와 같은 스레드 지시는 기존 프롬프트 경로로 전달하며 전체 CLI 세션을 새 대화로 자동 복제하지 않는다. 이미 수락한 CLI/Claude/native 실행 및 continue는 원래 담당 경로에서 마친다.

새 네이티브 실행은 채널 전체1개이며 실행 중인 CLI도 새 슬롯을 사용한다. 전환 이전 네이티브 등록은 보존하되 새 세대 슬롯과 구분한다. 해당 대상 대화의 실제 busy/접수 미확인은 계속 차단한다. 시작 전에 기존 pressure/disk/load 자원 조건을 검사한다. 우선순위·영업 pause·Notion 상태 자동 접수 중지는 유지한다.

`IdePanels.prepare(ROOT)`는 기존 확장의 새 패널 인터페이스를 초기화할 뿐 모델 지시·Slack 접수·기존 대화 이력 읽기를 하지 않는다. 현재 버전 고정 어댑터의 지원 여부를 확인해야 하며 버전이 바뀌면 실패를 숨기지 않는다.

VS Code 메뉴 `Terminal > Run Task`에서 `03릴스: Codex 앱 상태`, `03릴스: Codex 앱 필요 시 열기`, `03릴스: Codex 앱 작업 종료`를 제공한다. 열기/종료에는 같은 작업ID를 사용한다. 프로세스 명령이므로 사용자 입력을 shell로 실행하지 않는다.

앱 제어기는 전용 `desktop-control-state`에 소유권만 기록하고 운영 큐/DB/인증을 수정하지 않는다. 이미 켜진 앱은 항상 보존한다. 이 기능이 처음 연 앱도 다른 작업 lease·프로세스 변경·변경된 대화의 종료 미확인·손상/불명 로그면 종료를 보류한다. `SIGKILL/pkill`은 사용하지 않고 앱의 정상 Quit만 요청하며 앱이 거절하면 강제하지 않는다. 소유권/롤아웃 상태 검사는 보수적인 보조 검사이며 OS의 원자적 사용자 활동 잠금이나 작성 중 문서 검증을 보장하지 않는다. 앱에 직접 작업을 전달하는 기능은 별도이고 자동으로 임의 대화를 만들지 않는다.

테스트: `python3 -B -m unittest test_vscode_primary test_desktop_app_control test_headless_codex test_claude_runner test_ide_bridge test_workflow_context test_queue_wait_reports test_execution_metrics -q`. 테스트·실제 준비/메타데이터 조회·실제 Slack 응답 검증은 각각 구분한다.
