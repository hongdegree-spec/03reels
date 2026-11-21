# 원고작성 PC 전용 연결 — 2026-11-12

> **2026-11-21:** 아래 원고 전용 중앙 RPC는 이력이다. 현재 검토 기준은 [작업별 PC 배정](../device-setup/PER_JOB_PC_ROUTING.md)이며 기존 두 Windows 경로를 다시 활성화하지 않는다.

> 2026-11-13 사용자 변경: 신규 운영은 [PC_DIRECT.md](PC_DIRECT.md)의 채널별 기기 고정·
> PC 직접 Slack 수신을 사용한다. 아래 중앙 큐/SSH/RPC 절차는 이력이며 새로 시작하지 않는다.

## 목표와 현재 검증 경계

공유 코드는 비공개 `hongdegree-spec/03reels`에 두고 맥북·PC는 **같은 고정 커밋의 깨끗한
별도 체크아웃**을 사용한다. GitHub는 코드 배포처이며 원고 실행 서버가 아니다.
맥북이 기존 Slack 접수·작업 상태·최종 외부 저장을 담당하고 PC는 원고 작업을 실행한다.
운영 SQLite를 기기 간 복사하거나 PC에 별도 Slack 감시를 켜지 않는다.

2026-11-12 개발 환경은 클라우드 Linux `/workspace`였다. 실제 맥북·PC의 명령 도구,
운영 설정·SSH 연결·인증은 연결되지 않았다. 이 구현의 로컬 HTTP 모의 왕복 검사는
실제 PC 원고 작성·운영 배포·Work 브라우징 성공을 뜻하지 않는다.

## 실행 흐름

1. 맥북의 기존 `ide_bridge.py`가 원고작성 채널 C0C6JKKBCHH의 참여자 지시를 정상 접수한다.
2. 이 채널은 `pc_route.py`로만 신규 배정한다. 설정 누락·PC 부재 시 대기하고 Mac 로컬
   Codex/Claude로 폴백하지 않는다. 채널 내 개발 지시도 이번 채널 고정 정책에 포함된다.
3. 맥북의 로컬 `pc_dispatch.Queue`가 요청 ID·입력 해시·코드 버전을 저장한다.
4. PC 작업자가 인증된 연결로 준비 상태를 등록하고 작업 하나를 원자적으로 가져간다.
5. PC가 영수증을 로컬에 기록하고 중앙에 실행 접수를 확인한 뒤 기존 원고 기능을 수행한다.
6. 결과 JSON을 같은 영수증으로 반환하고 맥북이 원래 Slack 스레드에 보고한다.
   Notion 저장은 기존 중앙 담당자의 최신 페이지 재조회·plan/verify 인계를 유지한다.

PC가 사용할 backend는 `--backend codex-exec`로 명시한다. 기존 macOS 전용
VS Code 프로세스/inspector 제어를 Windows에서 작동한 것으로 모사하지 않는다.
원고 작성기·고객 가이드·prepare/plan/verify는 재사용하고 Codex sandbox는 workspace-write다.
CLI의 비대화형 승인 차단은 제한으로 보고하며 full-access로 풀지 않는다.

## 배포 순서

작업을 실행하는 두 로컬 기기에 접근 가능한 담당자가 다음 절차를 수행한다. 이 문서만으로
원격 설치나 서비스 시작이 이루어지는 것은 아니다.

1. 진행 중인 작업과 담당 대화·미확인 제출을 확인하고 보존한다. 코드 업데이트는 별도
   체크아웃에 적용하고 기존 실행 중 소스를 변경하지 않는다.
2. 두 기기에서 같은 게시 커밋을 checkout하고 `verify_source.py --strict`, 기존 작성기
   smoke 검사를 수행한다. PC는 WSL2 Ubuntu와 기존 추출기 환경을 준비한다.
3. 양쪽의 정상 인증·비밀 저장 경로에서 동일한 32자 이상의 `REELS_PC_TOKEN`을 설정한다.
   토큰을 프롬프트·Slack·Git·명령줄 인자에 넣지 않는다. 모델 자식 프로세스에는 전달하지 않는다.
4. 맥북의 기존 `ide-bridge-config.json`에 아래 설정을 추가한다. 실제 절대 경로로 바꾸되
   이 운영 설정은 Git에 올리지 않는다.

```json
{
  "pc_remote": {
    "enabled": true,
    "source_checkout": "/actual/pinned/03reels",
    "queue_state": "/actual/pinned/03reels/device-setup/local/pc-queue",
    "released_threads": []
  }
}
```

`released_threads`는 기존 맥북 대화의 실행 종료·접수·후속 연결을 확인한 뒤 인계하도록
명시한 Slack parent만 넣는다. 실행 중·미확인 스레드를 목록에 넣어 강제 이전하지 않는다.
새 테스트 스레드는 이전 담당 대화가 없어 이 목록이 필요하지 않다.

5. 동일 체크아웃에서 맥북의 중앙 큐 서버를 시작한다.

```sh
python3 -B auto-dev-agent/pc_dispatch.py serve --port 8765
```

서버는 127.0.0.1에만 바인딩한다. 이미 승인·구성된 SSH 접근이 있으면 PC에서 로컬
포워딩 `ssh -N -L 8765:127.0.0.1:8765 <실제 맥북 SSH 호스트>`를 사용하거나 별도로
설정된 HTTPS 프록시로 연결한다. SSH 호스트·계정·포트·인증을 가정하지 않는다.
공개 HTTP로 토큰이나 고객 입력을 전송하지 않으며 임의로 방화벽/포트를 개방하지 않는다.

6. PC의 같은 소스 체크아웃에서 실행 전 검사를 수행한다.

```sh
python3 -B auto-dev-agent/pc_dispatch.py doctor
python3 -B auto-dev-agent/pc_dispatch.py worker --url http://127.0.0.1:8765 --backend codex-exec --once
```

`doctor`는 WSL2, 실제 Codex 로그인, 필수 가이드, 깨끗한 소스 커밋, 디스크20GiB·CPU를
확인한다. RAM은 시작 조건이 아니다. `worker`는 실제 PC에서만 실행하며 클라우드
환경을 PC로 등록하지 않는다. `--once`를 빼면 대기 작업을 계속 확인한다. OS 서비스
등록·자동 시작·터널 상시화는 실제 연결 확인 후 별도 설정한다.

## 실패·복구·업데이트

- 중복 Slack 이벤트는 같은 작업 ID로 귀결된다. 내용이 달라지면 자동 덮어쓰지 않는다.
- 담당권 확보는 SQLite 트랜잭션 안에서 이루어진다. 같은 스레드의 후속은 직렬화한다.
- PC 준비 보고는 60초 이내만 유효하다. 준비 보고 만료는 작업 담당권 만료가 아니다.
- `claimed`/`running`은 연결 단절·시간 경과 때문에 재전달하지 않는다. PC의
  `device-setup/local/pc-jobs/<id>/claim.json`, 결과·실행 기록을 확인해 복구한다.
- 토큰·영수증·원본이 일치할 때 동일 결과의 재전송만 허용한다. 다른 결과는 거부한다.
- 중지는 대기 작업을 취소한다. 이미 실행 중인 PC 작업의 원격 프로세스 중단은 아직
  자동화하지 않았으며 중앙에서 종료 확인 전 다른 기기로 재실행하지 않는다.
- 큐는 생성된 소스 커밋에 고정된다. 다른 릴리스로 열면 거부한다. 배포 시 기존 큐를
  먼저 회수·정리하고 세대별 별도 큐 경로를 설정한다. 작업 도중 자동 git pull하지 않는다.
- Work 우선·미연결 시 실제 로컬 Chrome 대체는 2026-11-10 최신 WORK_BROWSER.md를 따른다.
  로컬도 연결되지 않거나 실제 접근 거부면 해당 단계는 미실행으로 기록한다. 음성 원문
  추출과 전체 coverage 검증은 생략하지 않는다. 브라우징 없이 레퍼런스 분석·완료를 만들지 않는다.
- 원격 CLI에는 기존 앱의 모든 커넥터가 자동 승계되지 않는다. 실제 도구·고객 자료·
  Notion 인계 가능 여부를 별도로 확인한다. 호출 불가능하면 필요한 단계는 차단한다.

## 요식업 시험

새 Slack 스레드에서 PC 전용으로 요식업 사업 소재 조사·세부 주제 후보 준비를 요청한다.
일반 소재 지정만으로 최종 세부 주제 승인을 추정하지 않는다. PC의 실제 worker ID·소스
커밋·작업 영수증·생성 결과를 확인한 뒤에만 PC 실행 통과로 기록한다. Work/허용된 로컬
연결과 자료가 모두 없으면 관련 조사 단계는 보류다. 실제 게시·Drive 전송·업무DB 완료
변경은 시험에 포함하지 않는다.

기록: PC의 claim.json/prompt.md/events.jsonl/final.json/metrics.json과 중앙 영수증.
토큰은 CLI가 제공한 원본 usage만 보존하고 미제공은 null이다. RSS는 Linux 자식 프로세스
최대치(KiB)이며 PC 전체 RAM 또는 프로세스 트리 합계로 해석하지 않는다.

검사 명령:

```sh
cd auto-dev-agent
python3 -B -m unittest test_pc_dispatch test_pc_route test_ide_bridge test_headless_codex test_vscode_primary -q
cd ../device-setup
python3 -B -m unittest test_assignment test_prepare_source test_verify_source test_publish_source -q
```
