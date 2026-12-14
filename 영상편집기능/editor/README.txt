촬영본 → 편집 초안 (2단계-B)
===========================
03reels 루트에서:
  node 영상편집기능/editor/cli.mjs draft /path/clip1.mp4 /path/clip2.mp4 --out /path/new-project --client sample --title "제목"
  node 영상편집기능/editor/cli.mjs normalize /path/new-project --check
  node 영상편집기능/editor/cli.mjs link /path/new-project
  node 영상편집기능/editor/cli.mjs deliver /path/new-project --channel C… --thread-ts 부모ts
link/deliver는 명시적으로 실행할 때만 세션/전송을 수행한다. 이미 열린 다른 사용자
세션을 끄지 않는다. draft는 세션 전역 잠금을 사용하지 않는다.

편집·음성 보정 정규 기준은 ../CUT_EDITING_GUIDE.md(컷 감각·발화 보호·컷 간격)와
../AUDIO_RESTORATION_GUIDE.md(표준 라이브러리·강도 분기·목표 음량)이며, 이 README보다
우선한다. 출력 음량은 통합 -13.5~-13.0 LUFS(목표 -13.0), True Peak -1.0 dBTP 이하,
클리핑 0이고 guide_check.py와 edit-guide.mjs가 같은 값을 강제한다.
소음이 많은 본편은 기존 풀 강도(DeepFilterNet3 감쇠 제한 없음), 소음이 적은 본편은
약한 강도(감쇠 제한 6~10dB + dry/wet)로 처리한다. 이 저장소에는 그 실행 코드가 없고
산출 MP4를 guide_check.py로 검사한다.

입력 순서대로 컷을 배치한다. 원본은 변경/복사하지 않고 경로와 SHA-256을 기록한다.
프로젝트 assets/에는 FFmpeg로 재인코딩한 편집용 프록시만 만든다(원본 복제본 아님).
1080x1920 / 30fps / H.264+AAC, 회전 메타데이터 적용 후 중앙 크롭한다.
가변 fps는 전체 프레임 PTS 간격으로 감지하고 CFR 프록시로 바꾼다.
손상 파일, 오디오 없음/다중 트랙, 1프레임 초과 A/V 시작 차이, 전체 무음,
0.6초 미만 발화 클립, 기존 출력 디렉터리는 거절한다. 실패한 새 프로젝트는 정리한다.

전사: script-extractor/.venv/bin/python으로 editor/transcribe.py 실행.
script-extractor 애플리케이션은 import/수정하지 않는다. faster-whisper 1.2.1,
기존 Systran/faster-whisper-small 캐시, CPU int8, 한국어/단어 시간 사용.
모델 다운로드는 하지 않는다. 캐시가 없으면 MODEL_CACHE_MISSING으로 중단한다.
재현 근거: https://github.com/SYSTRAN/faster-whisper (MIT), 설치된 vad.py / transcribe.py.
Silero VAD v6의 발화 구간별 독립 전사로 반복 문장 누락을 줄인다.
캐시 키는 원본 SHA-256 + 모델 snapshot + 설정 + 라이브러리/어댑터 버전이다.
디자인/제목만 달라지면 전사를 재실행하지 않는다. .runs/transcripts/에 저장한다.
동일 캐시 동시 실행은 lock으로 거절하며, 중단 후 남은 lock은 PID 확인 후 정리한다.

컷은 VAD+단어 구간의 합집합에서 1초 이상 무음만 분리하고 앞뒤 0.15초를 둔다.
짧은 호흡은 유지하며 범위를 바깥쪽 프레임에 정렬한다. VAD가 잡은 말끝을 보호한다.
자막은 14자 이내 줄바꿈, 최대 2줄, 최소 18프레임(0.6초)이다.
읽기 기준/타이밍을 만족 못 하는 빠른 발화는 CAPTION_DENSITY로 중단하고 검토한다.
단어 시작은 VAD 발화 범위로 제한하고 원래 ASR 시간도 캐시에 남긴다.
자막 data-cut-id, data-source-start/end는 촬영본 기준 표시 구간,
data-word-start/end는 첫/끝 단어 시간, data-start/duration은 컷 장면 상대 시간이다.
수동 편집 후 draft를 재실행해 덮어쓰지 않는다. 편집은 장면 HTML을 기준으로 한다.
제목(선택)은 root의 전체 길이 요소다. 레이아웃 portrait-caption v1,
Pretendard 1.3.9(OFL)은 기존 .runs/stage0/project/assets/의 검증된 파일을 재사용한다.
초기 환경에서 이 파일들(Pretendard WOFF2, OFL, gsap.min.js)이 없으면 준비가 필요하다.

보고서 draft-report.json: 입력 해시/경로/회전/VFR, 원래/초안 길이, 컷 in/out·사유,
무음 제거량(프레임 끝 버림 별도), 자막 시간, 재촬영 후보, 캐시 적중, 고객/레이아웃 버전.
동일 문장 후보는 공백/구두점 정규화 후 정확 일치만 탐지하며 자동 삭제하지 않는다.
ASR 오인식·유사 문장과 모든 단어의 실제 발화 시각은 사람이 검토해야 한다.
고객 ID는 구분용 메타데이터이며 고객별 디자인 규칙을 자동 적용하지 않는다.

검증(합성 자료): lab/stage2b/make_sample.py, experiments/stage2b-draft.json.
  npm test --prefix 영상편집기능/editor
  PYTHONDONTWRITEBYTECODE=1 script-extractor/.venv/bin/python -m unittest discover -s 영상편집기능/editor/test -p 'test_*.py' -v
Python 전체 테스트는 faster-whisper가 있는 위 venv로 실행한다. Slack 테스트는 HTTP 모의다.
실촬영본/실제 iPad 검증과 Slack 첨부 수신은 아직 별도 작업이다.

타임라인 편집 — 1단계-B

Slack 전달 CLI — 2단계-A
  node 영상편집기능/editor/cli.mjs link <project>
  node 영상편집기능/editor/cli.mjs deliver <project> --channel <C…> --thread-ts <부모ts>
에이전트 절차는 ../SLACK_COMMANDS.md 참조. 기존 브리지 코드는 변경하지 않는다.
link는 관리 세션을 시작하고 로컬 URL 및 사용자 허용 시 실행할
  tailscale serve --bg --http=8080 <localUrl>
명령 초안을 출력한다. 실제 serve는 실행하지 않는다. tailnet URL은 프록시 설정 후
http://<tailnet-host>:8080이다. 허용된 해당 프록시는 세션 종료 시
  tailscale serve --http=8080 off
로 해제한다. 보존 지시가 있는 사용자 세션·serve는 건드리지 않는다.
기존 session start 명령의 HTTPS 초안과 달리 link는 현재 운영 결정인 HTTP :8080을 쓴다.

deliver는 해당 프로젝트의 열린 세션을 종료하고 새 MP4를 렌더한다. ffprobe로
1080x1920·30fps·H.264/AAC·예상 길이(1프레임 이내)를 재확인한 뒤 Python 3.13
slack_upload.py를 호출한다. 결과 JSON: mp4, durationSeconds, upload, exitCode.
실패 시 결과 MP4는 보존한다. render만 실행하면 Slack 전송은 하지 않는다.

  python3.13 영상편집기능/editor/slack_upload.py --auth-only
  python3.13 영상편집기능/editor/slack_upload.py <mp4> --channel <C…> --thread-ts <부모ts>
인증은 content-pipeline/slack_api.py token()(환경변수/키체인), TLS는
notion_api.tls_context와 https_transport.Handler를 읽기 전용 import로 재사용한다.
시작 시 auth.test의 x-oauth-scopes에서 files:write를 확인한다. 없으면 업로드
API를 호출하지 않고 “Slack 앱에 files:write 추가·재설치 필요”, 종료 코드 3이다.
--auth-only는 권한이 생겨도 파일을 전송하지 않는다. 다른 실패는 코드 1이다.
정상 경로는 getUploadURLExternal → 파일 바이트 POST → completeUploadExternal
(channel_id, 부모 thread_ts, initial_comment)다. 별도 chat.postMessage는 호출하지 않는다.

누락·빈 파일 및 1GB(1,000,000,000바이트) 초과 파일은 거절한다. 파일을 디스크에
고정하고 SHA-256을 계산해 같은 바이트를 스트리밍한다. 전체 파일을 RAM에 올리지 않는다.
.runs/deliveries/deliveries.sqlite3의 SHA-256 + 워크스페이스·채널·부모 스레드 키로
동일 첨부를 막는다. 성공 재요청은 duplicate/코드 0, 진행 중·실패·결과 미확인은
DELIVERY_UNCERTAIN으로 중단한다. 기록을 자동 삭제하거나 무조건 재시도하지 않는다.
재렌더 파일은 바이트가 달라질 수 있으므로 실패한 전달의 재시도는 기존 MP4를
기준으로 판단한다. 토큰·전체 응답 헤더·서명 URL은 출력/기록하지 않는다.

테스트(네트워크 업로드 없음):
  npm test --prefix 영상편집기능/editor
  PYTHONDONTWRITEBYTECODE=1 python3.13 -m unittest discover -s 영상편집기능/editor/test -p 'test_*.py' -v
업로드는 HTTP 응답 모의, deliver는 업로더·렌더/세션 주입 모의로 검증한다.
세션 통합 테스트는 각 테스트의 독립 runs 디렉터리를 사용하며 사용자 세션을 종료하지 않는다.
실제 Slack 파일 첨부는 권한 추가·재설치와 별도의 실제 전송 허용 뒤 확인해야 한다.

채택 구조: (a) 컷별 외부 장면 파일 + HyperFrames native composition host.
장면 파일 안에 음성 포함 video와 그 컷의 자막을 배치한다. root에서는
<div id="cut1" data-composition-id="scene1" data-composition-src="./scene1.html"
     data-start="0" data-duration="7" data-playback-start="0"></div>
형태로 장면을 배치한다. 자막 시간은 장면 기준이며 파일을 외부에서 고쳐
컷을 따라가게 만들지 않는다. 분할 시 편집기가 host의 playback-start를
저장하고 원본 영상·자막의 구간을 재생한다. 삭제해도 장면 파일은 남는다.
같은 파일 안의 중첩 composition (b)은 분할 후 영상 누락을 재현해 제외했다.

실행 (03reels 루트 기준, Node 22 / 기존 FFmpeg·ffprobe 사용)
  npm ci --prefix 영상편집기능/editor
  python3 영상편집기능/lab/stage1/prepare.py
  python3 영상편집기능/lab/stage1b/prepare.py
  npm test --prefix 영상편집기능/editor
prepare는 기존 샘플을 덮어쓰지 않는다. stage0의 검증된 Pretendard/GSAP
자료를 재사용한다. 파일 I/O 테스트에는 stage1·stage1b 샘플 자산이 필요하다.
UI 자동 조작 기록: .runs/stage1b/evidence/browser-actions.py
검증 결과: experiments/stage1b-native-undo.json

편집 세션
  node 영상편집기능/editor/cli.mjs session start <프로젝트 디렉터리>
  node 영상편집기능/editor/cli.mjs session status <프로젝트 디렉터리>
  node 영상편집기능/editor/cli.mjs session extend <프로젝트 디렉터리>
  node 영상편집기능/editor/cli.mjs session stop <프로젝트 디렉터리>
start/extend는 --ttl-seconds N을 받을 수 있다. 기본 7200초(2시간), 1~86400초.
extend는 명령 실행 시각부터 TTL을 다시 계산한다. start가 반환하는
127.0.0.1 빈 포트의 URL을 Mac Chrome에서 연다. preview만 띄우며 브라우저는
자동으로 열지 않는다. 프로젝트당 하나, 전체 하나의 관리 세션만 허용한다.
.runs/sessions/active.json과 프로젝트 해시.json에 pid·previewPid·port·project·
startedAt·expiresAt·originalWriteForbidden을 기록한다. active.json이 전체 잠금이다.
worker 종료 시 preview를 정리한다. SIGKILL 뒤에는 status/start가 소유 프로세스를
확인하고 고아 preview와 오래된 잠금을 정리한다. 살아 있는 다른 세션은 거절한다.
Tailscale 상태만 읽고 로그인 상태면 serve 명령 초안을 반환한다. 실행하지 않는다.
로그아웃이면 “맥북·iPad Tailscale 로그인 필요”를 안내한다.

직접 편집과 undo/redo
  node 영상편집기능/editor/cli.mjs watch <프로젝트 디렉터리>
watch는 이제 세션 유무와 관계없이 검사만 한다. HTML 변경을 디바운스하고
보정 필요/검사 오류를 보고하며 원본 파일·편집기 undo 이력에 쓰지 않는다.
Ctrl+C 또는 SIGTERM으로 종료한다. 세션 종료가 별도로 실행한 watch를 종료하지는 않는다.
컷별 장면 구조에서 삭제·분할·트림과 native undo/redo를 사용한다. 캔버스에서
자막을 더블클릭하면 장면 파일의 자막 문구·폰트·위치를 수정할 수 있다.
장면 하나를 여러 host/분할 조각에서 공유하면 자막 수정도 공유된다.
분할 조각마다 서로 다른 문구/스타일을 넣는 독립 복제 기능은 이번 범위 밖이다.
타임라인 트림 뒤 남는 빈 구간·root 전체 길이는 렌더 사본에서 보정한다.
따라서 편집 중 표시되는 전체 길이와 최종 출력 길이가 다를 수 있다.

자연어/파일 수정 경로 (편집 세션을 먼저 종료)
  node 영상편집기능/editor/cli.mjs normalize <project> --check
  node 영상편집기능/editor/cli.mjs normalize <project> --write
  node 영상편집기능/editor/cli.mjs apply <project> <candidate.html> --expect-hash <SHA-256>
원본을 읽은 시점의 SHA-256과 수정 후보 HTML을 준비해 apply에 전달한다.
apply는 세션 확인 → 후보 검사·보정 → 원본 해시 확인 → 스냅샷 → 원자적 저장을
수행한다. 세션 중 normalize --write와 apply는 SESSION_WRITE_FORBIDDEN으로 거절한다.
후보가 오래됐거나 저장 직전 파일이 달라지면 HASH_CONFLICT, 재시도 없이 중단한다.
apply는 root index.html 후보용이다. 장면 파일의 자연어 수정은 세션 종료 후에만
수행하고 normalize --check/--write로 전체 참조 검사를 거쳐야 한다.
이 잠금은 제품 CLI/API의 쓰기를 통제한다. 임의 VS Code 저장·셸 쓰기·별도로
실행한 preview까지 OS 수준으로 가로막지는 않는다. 운영 경로는 session 명령을 쓴다.
Slack 호스트의 자연어 실행기 연결은 아직 하지 않았다.

렌더
  node 영상편집기능/editor/cli.mjs render <project>
원본 검사 → 프로젝트별 동시 렌더 잠금 → 실행별 사본 → 사본 보정 → 사본
normalize --check → 고정 HyperFrames CLI → ffprobe 검증 순서다. 세션 중에도
렌더할 수 있고 원본 HTML과 장면 파일에는 쓰지 않는다. 원본 변경 감지 시 중단한다.
.runs/renders/<프로젝트 해시>/<실행 ID>/video.mp4에 새 결과를 만든다.
길이 1프레임 이내, H.264/AAC·30fps 검증. 실패/취소/10분 초과 시 부분 MP4를
제거하고 failure.json을 남긴다. 편집기 자체 Export는 이 래퍼를 거치지 않는다.
원본 총 길이와 빈 구간 보정이 필요하면 반드시 이 렌더 명령을 사용한다.

지원 계약과 검사
- 30fps, 1배속, root + 외부 장면 파일 한 단계. 각 장면은 하나의 음성 포함
  video가 0부터 장면 끝까지 차지하며 muted가 없어야 한다. 자막은 장면 기준.
- 장면 원본과 자식 시간은 미리 1/30초 경계에 작성해야 한다. 내부 시간 변경이
  격자를 벗어나면 SCENE_FRAME_ALIGNMENT 오류로 거절한다. host 경계는 반올림한다.
- root host의 start/duration/playback-start를 보정하고 기본 빈 구간을 닫는다.
  뒤 host의 data-keep-gap="true"는 해당 앞 간격을 보존한다.
- root 전체 기준 제목/BGM은 data-role="global". BGM 원본은 전체 길이 이상 필요.
- 폰트 파일·미디어·한글 글리프·음수/NaN·주영상 겹침·원본 범위 초과를 검사한다.
  한글은 선언된 각 폰트에서 검사한다. 일반적인 CSS 폰트 대체 전체를 보장하지 않는다.
- 로컬 자산만 지원한다. 각 HTML 파일 폴더 밖 상대 경로, 원격 자산, 외부
  stylesheet, 깊은 중첩, 시간 컨테이너 (b), 조각별 독립 자막 편집은 미지원이다.
- 모든 컷 삭제는 0초 프로젝트가 되고 렌더는 EMPTY_PROJECT로 거절한다.
- 기존 flat 보정기(원본 기준 data-cut-id 자막)는 유지하되 자동 watch 쓰기는 폐기했다.
  native 구조에 파생 자막 조각 생성이나 스냅샷 revert 대안을 추가하지 않았다.
- --check: 정상 0, 보정 필요 2, 오류 1. 수정은 .runs/revisions/에 스냅샷 후
  임시 파일 fsync → SHA-256 재확인 → rename. 불변 속성·스타일·요소 순서는 보존한다.
  커널 수준 CAS는 아니므로 비협조적 외부 쓰기와 극히 짧은 경쟁 구간은 남는다.

범위와 판정
합성 MP4 구조 검증이며 실촬영·실제 iPad·Slack 전달·Tailscale 접속 검증은 아니다.
원본 대비 발화 오차가 올바른 음성 기준이다. 앞선 절대 발화 지연 판정은 폐기했다.
(a)에서 외부 보정 쓰기 없이 native undo/redo가 동작하므로 이 구조를 채택한다.

Reviewed multi-file assembly (selected segments only):
  node cli.mjs assemble /absolute/config.json
Config: {sourceRecords:[absolute JSON paths], review:{sources:[{sha256,excludedReason}],
  script:[{id,section,text}], takes:[{sourceIndex,firstWord,lastWord,scriptIds,reason}],
  corrections:[{sourceIndex,wordIndex,before,after}], uncertainties:[]},
  out:newProjectDirectory, styleFile:absoluteStylePath, title:authoredTitle}.
Source record: {filename,sha256,probe,audio:{audioTrack},transcript} from full-source
transcription. Word indices are inclusive, zero-based. Takes specify script order
across all files. Missing script IDs are listed in cuts.json, never inferred away.
A correction changes subtitles only and keeps spoken audio/time coordinates.
This path decodes selected video GOPs only; it does not claim full-source video
payload validation. Original hashes are checked before and after assembly.

블록 테이크 비교 (native Studio 0.8.211)
- compare <config.json>: sourceProject/report/styleFile/out/blocks를 받아 별도 복사본 생성.
  blocks는 현재 장면을 순서대로 한 번만 분할하며, 사람이 검토한 후보 sourceIndex/firstWord/lastWord/number/complete/note를 받는다(블록당 최대 5개).
- swap <compare-project> --block N --take N [--out 별도프로젝트] [--allow-partial]: 원본 대신 새 사본에 블록 교체·ripple. 수동 장면/제목/스타일 보존, cuts.json과 swap.json 갱신.
- render <compare-project>: Studio에 저장된 data-hidden을 읽고 켜진 후보를 새 출력용 사본에 적용. 블록별 복수 후보·부분 후보 자동 적용·동시 저장 충돌·연결이 깨진 장면은 거부.
- 비교: Timeline의 B번호 메인 선택 → Design 눈(Hide element), 후보 트랙의 눈(Show track). 복원은 반대로. native Solo/자동 메인 음소거는 없음.
- Studio 자체 Export는 위 swap/ripple 어댑터를 호출하지 않는다. 출력은 CLI render로 한다. 마지막 긴 후보를 위한 preview 길이와 기본 main 출력 길이는 별도다.
- 원래 프로젝트 편집 세션은 유지하고 비교본만 별도 preview로 연다. 새 명령은 열려 있는 비교본을 덮어쓰지 않는다.
