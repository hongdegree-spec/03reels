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

기획·실패/이관/롤백: [건별 배정 설계](DYNAMIC_ASSIGNMENT.md).

과거 결정/기능 기록:

# PC·맥북 원고작성 시험 준비 — 2026-11-09

2026-11-13 최신 연결은 [PC 직접 Slack 접수](../auto-dev-agent/PC_DIRECT.md)를 따른다.
원고 채널은 PC, 개발 채널은 Mac이며 원고 수신에 Mac 중앙 서버·SSH가 필요하지 않다.

## Slack 스레드의 GitHub 소스 연결

`auto-dev-agent/github_source.py`를 기존 `ide_bridge.job_prompt`에 연결했다. 명시한 Slack
채널·parent에만 고정 GitHub 체크아웃을 사용하며, 다른 스레드와 적용 시각 이전에 접수한
작업/이어하기는 보존한다. 소스는 매 입력 생성 전에 origin·commit·작업 트리·manifest를
검사한다. 검증 실패 시 원본 코드로 조용히 폴백하지 않는다.

설정은 Git 제외 `device-setup/local/slack-github-source.json`의 `bindings`에 둔다.
키는 `채널ID:parent`, 값은 `enabled`, `activated_after`, `repository`, `commit`,
`manifest_sha256`, `checkout`이다. 체크아웃은 `device-setup/local/git-runs/` 아래의 전용
폴더여야 한다. 새 버전은 새 체크아웃으로 검증한 뒤 유휴 스레드에 적용하며 실행 중인
체크아웃을 pull/reset하지 않는다. 원격 최신 코드를 매번 자동 업데이트하는 기능은 아니다.

Slack 접수·대화·큐·인증·고객 원문은 맥북의 기존 운영 경로에 남는다. 기존 VS Code 담당
대화의 작업 디렉터리를 바꾸지 않고, 코드·가이드·검증기 경로를 GitHub 체크아웃으로
명시해 실행한다. 실제 모듈 경로와 고정 커밋을 결과에 남긴다. 이 입력 연결 검사와 실제
모듈 실행 검사를 구분하며, 새 Slack 메시지의 실제 수신까지 시험하지 않았다면 그렇게 기록한다.

이번 시험 대상은 가장 최근 지시/후속 시각 기준 최태영의 ‘유산균 선택 기준·제품 추천’
스레드다. 기존 담당 작업은 이미 작성·Notion 저장을 마쳤으므로 같은 원고를 새로 생성하지
않고, 최신 원격 원고와 기존 작성본으로 GitHub 소스의 prepare/plan/verify를 검사한다.
기존 PC/맥북2건 배정과 이번 단일 스레드 연결 시험은 구분한다.

기존 클라우드·윈도우 분담 계획의 첫 실험이다. 먼저 공통 코드 사본과 PC 실행 환경을
준비하고, 서로 다른 Slack 원고 요청을 각 기기에서 한 건씩 실행한다. 기존 제작 기능을
새 템플릿으로 대체하지 않는다. [PC·맥북 배정 기준](ASSIGNMENT.md)의 설정과 판단 코어를
추가했다. 실제 자동 전달·원격 담당권/접수·결과 회수는 아직 연결되지 않았다.

## 최신 업무 배정 설정

기존 스레드는 같은 기기·채팅을 유지한다. 새 스레드는 실행 가능한 기기 중 진행 건수가
적은 곳으로 배정하고, 동률이면 원고 PC·개발/기타 맥북이다. PC는 우선 원고 경로만
대상으로 준비한다. 배정 계산에 AI 호출·예상 작업시간·RAM 검사를 넣지 않는다.
Slack 접수는 맥북 한 곳, 원고 우선·채널 내 FIFO·같은 스레드 직렬화·실제 공유 자원
충돌 확인·영업 중지는 유지한다. 구체적인 설정/입력 계약/실행 미연결 범위는
[ASSIGNMENT.md](ASSIGNMENT.md)에 있다. 아래 2건은 기존 개별 시험 배정 기록이다.

## 현재 상태와 진행 순서

1. 맥북의 원본 코드·가이드 확인과 기존 작성기 오프라인 검사.
2. `prepare_source.py`로 소스 사본·파일별 SHA-256 목록을 생성하고 게시할 파일을 검토.
3. GitHub [hongdegree-spec/03reels](https://github.com/hongdegree-spec/03reels) **비공개** 저장소에
   검증한 공유 소스를 최초 게시했다. 공유용 사본의 origin을 연결했고 원본 운영 폴더의
   Git 설정과 기존 변경은 보존했다.
4. 사용자의 후속 ‘맥북 개발·GitHub 연결·업로드 진행’ 지시 범위에서 검증한 사본의
   초기 커밋·푸시를 진행했다. GitHub CLI 로그인 계정과 원격 커밋·비공개 상태를 확인했다.
5. PC의 Windows/WSL/VS Code 설치 상태 확인 → 설치·로그인 → 별도 코드 사본 clone.
6. 같은 소스 manifest의 PC 오프라인 검사 → 기기별 인계·기존 실행 상태 재확인.
7. 양쪽 실제 작업의 실행 구간이 겹치는지, 원고·출처·검수·저장 결과가 맞는지 검증.

사용자의 이번 지시는 지정한 두 작업을 기기별로 시험하는 범위다. 일반 운영의 전체 실행
상한, 영업 중지, Notion 상태 자동 시작 중지는 유지한다. PC에는 Slack 접수기·LaunchAgent·
자동 실행 서비스를 설치하지 않는다. 시험 시작 시 원래 담당 실행의 종료와 최신 상태를
재확인하고, 미확인이면 중복 시작하지 않는다. 두 기기의 SQLite/운영 큐를 복사·동기화하지 않는다.

## GitHub에 공유할 사본

```sh
python3 device-setup/prepare_source.py --out device-setup/local/source-20261109
```

지정된 원고 관련 기능 폴더의 직속 Python/JS 코드와 선택한 공통 문서·공개 후킹 자료만
복사한다. 다른 기능의 웹사이트·영상·실행 자료는 이번 원고 시험 소스에 포함하지 않는다.
운영 config·토큰·브라우저 프로필·고객별 runs·DB·모델·가상환경은 제외한다.
공통 개발/시험 문서에는 기존 사례 링크가 있을 수 있어 저장소는 비공개로 사용한다.
코드 내 인증값 형태 탐지는 보조 검사이며 모든 민감정보를 찾아낸다는 보장은 아니다.
원본 폴더 전체에서 `git add .`하지 않는다.

생성한 `SOURCE_MANIFEST.json`의 목록과 제외 결과를 검토한다. 검토용 소스 사본에서만
`git init`·파일 staging·초기 커밋·remote 연결·푸시를 진행했다.
맥북 운영 폴더의 Git 상태나 기존 변경을 재설정하지 않는다.

## PC에 설치할 것

| 위치 | 프로그램 | 목적 |
| --- | --- | --- |
| Windows | VS Code | 기존 Codex 작성 대화와 코드 작업 |
| Windows | WSL2 + Ubuntu | 기존 fcntl·SIGALRM 등 POSIX 코드 실행 |
| VS Code | Microsoft WSL 확장 | Ubuntu 폴더에서 VS Code 실행 |
| VS Code WSL 창 | OpenAI Codex 확장 | 같은 계정으로 별도 기기 로그인 |
| Ubuntu | Git, Python3, python3-venv, python3-pip | 코드 복제·작성기·검증기 |
| Ubuntu 추출 환경 | 기존 requirements.txt의 yt-dlp·faster-whisper·Playwright·imageio-ffmpeg | 원문 다운로드·ASR; 별도 설치 단계 |
| Ubuntu | FFmpeg | 기존 추출 의존성 보완 |

Codex 자체는 Windows 네이티브도 지원한다. 이번에는 저장소 코드의 Linux 의존성 때문에
WSL2를 선택한다. GitHub Desktop·유료 API·별도 클라우드 서버·Claude 설치는 첫 시험의
필수 항목이 아니다. Codex CLI는 기존 VS Code 확장 경로가 확인되면 별도 설치가 필수는
아니다. 직접 CLI 사용이 필요하면 공식 설치 절차로 추가한다.

### 1. PC PowerShell — 사용자 실행

먼저 일반 PowerShell에서 확인한다.

```powershell
Get-ComputerInfo | Select-Object WindowsProductName, WindowsVersion, OsBuildNumber
wsl --status
wsl --list --verbose
Get-Command code, git -ErrorAction SilentlyContinue
```

VS Code가 없다면 공식 설치 또는 Windows Package Manager를 사용한다.

```powershell
winget install --id Microsoft.VisualStudioCode --exact
```

WSL이 없다면 **관리자 PowerShell**에서 아래 명령을 실행하고, Windows의 안내에 따라
재부팅·Ubuntu 첫 사용자 생성을 마친다. 기존 배포판을 제거하거나 재설치하지 않는다.

```powershell
wsl --install -d Ubuntu
```

VS Code에서 Microsoft WSL 확장을 설치한다. 기존 WSL이 있으면 버전2인지 확인한다.
재부팅과 Ubuntu 사용자 암호·GitHub/ChatGPT 로그인은 사용자가 PC에서 수행한다.
암호·쿠키·API 키는 이 채팅이나 Git에 넣지 않는다.

### 2. Ubuntu — 사용자 실행

```sh
sudo apt-get update
sudo apt-get install -y git python3 python3-venv python3-pip ffmpeg
mkdir -p ~/code
cd ~/code
# GitHub 저장소의 최초 게시가 끝난 뒤 실행한다.
git clone https://github.com/hongdegree-spec/03reels.git
cd 03reels
code .
```

GitHub 로그인은 해당 PC의 인증 흐름으로 수행한다. 이 URL의 비공개 저장소는 최초 게시를
확인했으며 PC 계정에도 저장소 접근이 필요하다. 기존 `~/code/03reels`가 있으면 덮어쓰지
말고 현재 remote와 변경사항부터 확인한다. VS Code 좌측 하단의 `WSL: Ubuntu`를 확인하고
그 창에 Codex 확장을 설치·로그인한다. 프로젝트는 `/home/...` 아래에 둔다.

```sh
python3 -B device-setup/check_device.py --smoke --out device-setup/local/pc-preflight.json
# 원문 추출을 시작할 준비가 된 뒤에만 추가 패키지를 설치한다.
bash device-setup/bootstrap-wsl.sh --extractor
script-extractor/.venv/bin/python device-setup/check_device.py
```

`bootstrap-wsl.sh`의 기본 모드는 진단뿐이다. `--install`은 Ubuntu 시스템 패키지 설치,
`--extractor`는 기존 추출기 전용 가상환경 설치다. 모델 다운로드·영상 요청·원고 생성·
Slack/Notion 쓰기는 수행하지 않는다. requirements는 현재 미고정 버전이므로 실제 PC에서
호환 확인 후 설치 버전을 별도 기록한다. 초기 진단 JSON은 기존 파일을 덮어쓰지 않는다.

## 시험 작업 배정 — 고객 자료는 local/에만 보관

최신 **새 스레드 최초 요청 시각**을 기준으로 선택했다. 과거 스레드의 최신 답변 시각으로
순서를 바꾸지 않았다. 20:51 유산균 후속 요청은 이번 두 건보다 최초 요청이 오래된 별도 건이다.

| 기기 | 작업 | Slack 최초 요청(KST) | 이어갈 곳 |
| --- | --- | --- | --- |
| 맥북 | 최태영 릴스30 필수 영양제 | 11월9일 19:45:41 | 기존 페이지·레퍼런스4개; 원문 확보·분석부터 |
| PC/WSL2 | 최태영 릴스31 남녀·시기별 임신준비 영양제 | 11월9일 19:49:15 | 기존 페이지·레퍼런스7개; 원문 확보·분석부터 |

실제 Slack·Notion 링크, 원문 지시, 승인 범위, 클라이언트 자료, 저장된 체크포인트는
`local/trial-20261109/`에 따로 준비한다. 이 자료는 GitHub 코드 사본에 포함하지 않는다.
필수 영양제의 광범위한 소재 지정은 세부 주제 승인으로 확대하지 않는다. 전체 원문을
분석하고 구체적인 세부 주제 후보를 제시할 때 기존 승인 지점을 적용한다. 임신준비 건은
남녀·시기 구분 최종원고 지시를 그대로 인계한다.

원고는 기존 `reel_writer.py prepare → plan → verify`, 소재→구조→후킹→문장 가이드,
전체 원문 보존·별도 내용 검수·최신 페이지 재조회·사용자 편집 보존을 사용한다.
의학적 사실·권장량·대상·예외는 최신 공식 원문을 검증한다. 원문 미확보를 추정으로 채우지 않는다.
기존 준비 파일은 재사용하지만 오래된 스냅샷으로 실제 페이지를 덮어쓰지 않는다.

## 실제 시험 완료 기준

- 두 기기의 서로 다른 fingerprint/OS, 같은 소스 해시와 기기별 설치 버전 확인.
- 각기 다른 Slack parent·원고 page·작업 폴더 사용. 지정 작업 외 신규 원고 시작 없음.
- 기존 실행 종료/담당권 확인 후 한 기기에 한 작업만 시작. 실제 시작/종료 시각과
  겹치는 실행 구간을 기록해야 ‘동시 시험’으로 인정.
- 전체 원문·출처·검수·촬영 대본과 기존 내용 보존 검증. 실제 저장은 연결 도구가 있는
  담당자 1곳이 최신 페이지를 재조회해 수행하며 PC에 운영 비밀을 복사하지 않음.
- RSS 표본·실행시간·사용량이 실제 제공된 토큰만 기록. VS Code 구독 작업에서
  토큰이 제공되지 않으면 미확인으로 표시. 기존 execution_metrics.py의 CLI 로그 집계를
  재사용하되 앱/브라우저/Whisper 전체 계측으로 표시하지 않음.
- 서로 다른 원고 2건은 분산 실행 가능성을 확인하는 시험이다. 두 원고의 토큰·RAM 차이를
  기기 성능 우위나 절감률로 해석하지 않음. 동일 입력 비교는 후속 별도 시험.
- Work 클라우드 브라우저 연결이 없으면 해당 수집 단계는 미실행. 맥북 Chrome이나
  일반 웹검색 결과를 Work 실행 성공으로 바꾸지 않음. 기존 추출기 실행은 별도 단계로 기록.

## 공식 설치 근거 — 2026-11-09 확인

- [OpenAI: WSL과 VS Code 연결](https://learn.chatgpt.com/docs/windows/wsl)
- [OpenAI: Codex IDE 확장](https://learn.chatgpt.com/docs/codex/ide)
- [Microsoft: WSL 설치](https://learn.microsoft.com/en-us/windows/wsl/install)
- [Microsoft: VS Code WSL](https://code.visualstudio.com/docs/remote/wsl)
- [GitHub: 새 저장소 생성](https://docs.github.com/en/repositories/creating-and-managing-repositories/creating-a-new-repository)

GitHub 비공개 저장소의 최초 게시를 확인했다. PC의 실제 연결·설치·로그인과 두 기기
실제 원고 실행은 미확인이다.
맥북의 오프라인 검사 결과는 `local/` 진단 파일에서 확인한다.

## 맥북 소스 검증·최초 게시 도구

`verify_source.py`는 파일별 크기/해시, 경로·중복·심볼릭 링크, 소스 허용 목록과 생성한
Git 제외 규칙을 검사한다. `--strict`는 `.git/` 이외의 미등록 파일을 거부한다. PC에서 받은
사본도 같은 도구로 검사할 수 있으며 인계받은 manifest 해시까지 대조할 수 있다.
해시는 파일 무결성 검사이며 작성자 인증을 대신하지 않는다.

```sh
python3 -B device-setup/verify_source.py /소스사본 --strict
python3 -B device-setup/verify_source.py /소스사본 --expected-manifest 전달받은해시
```

`publish_source.py`는 기본 모드에서 게시 계획만 만든다. `--publish`를 지정했을 때만
GitHub CLI 로그인 계정, 대상 저장소 소유자·비공개 상태·빈 브랜치를 검사한 뒤 최초
커밋·비강제 푸시를 수행한다. 기존 브랜치/커밋이 있으면 보존하고 중단한다. 푸시 후 원격
커밋과 비공개 상태를 재조회한다. 응답 미확인은 자동 재시도하지 않고 별도 영수증에 남긴다.
Git 인증 helper는 해당 push 명령에만 적용하고 사용자의 전역 Git 설정은 바꾸지 않는다.

GitHub CLI는 공식 cli/cli 배포본2.103.3의 macOS arm64 ZIP과 공식 체크섬을 대조해
`local/tools/gh-2.103.3/bin/gh`에 설치했다. 이 바이너리·로그인 정보는 소스 사본에 포함하지 않는다.
Python 기본 CA 조회는 인증서 검증 오류로 실패했고 macOS 기본 curl의 정상 HTTPS 검증으로
다운로드했다. 인증서 검증을 해제하지 않았다.

```sh
# 로그인은 한 번만, GitHub의 정상 사용자 인증 흐름으로 수행한다.
device-setup/local/tools/gh-2.103.3/bin/gh auth login --hostname github.com --git-protocol https --web

# --publish가 없으면 외부 쓰기·커밋을 하지 않는다.
python3 -B device-setup/publish_source.py \
  --source /검증한소스사본 \
  --gh device-setup/local/tools/gh-2.103.3/bin/gh \
  --receipt device-setup/local/publication-plan.json

# 이번 사용자가 허용한 최초 게시 실행. 영수증은 소스 사본 밖의 새 파일로 지정한다.
python3 -B device-setup/publish_source.py \
  --source /검증한소스사본 \
  --gh device-setup/local/tools/gh-2.103.3/bin/gh \
  --publish --receipt device-setup/local/publication-receipt.json
```

연결된 GitHub 플러그인 인증은 CLI 인증과 별개다. 이번 맥북에서는 사용자의 최초 로그인
완료 뒤 저장소 생성·푸시·원격 커밋 재조회를 수행했다. 다른 기기는 각자 로그인해야 한다.
이번 도구는 최초 게시용이다. 게시 응답이 미확인이거나 이미 커밋이 있는 사본은 원격
상태를 먼저 조회하고 중복 커밋/재전송하지 않는다. 이후 양방향 동기화·자동 배정은 별도 범위다.

공식 근거: [GitHub CLI 로그인](https://cli.github.com/manual/gh_auth_login),
[비공개 저장소 생성](https://cli.github.com/manual/gh_repo_create),
[브랜치 조회](https://docs.github.com/en/rest/branches/branches).
