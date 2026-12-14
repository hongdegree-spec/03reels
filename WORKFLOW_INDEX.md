# 03reels 공유 소스 실행 색인

## 2026-12-14 영상편집·음성보정 정규 가이드

영상 편집은 `영상편집기능/CUT_EDITING_GUIDE.md`(컷 감각·발화 보호·컷 간격)와
`영상편집기능/AUDIO_RESTORATION_GUIDE.md`(표준 라이브러리, 소음량별 강도 분기,
목표 음량 `-13.0 LUFS`)를 최우선 기준으로 따른다. 두 문서는 일반 방법론이라
이 저장소에 포함한다. 고객별 `EDIT_GUIDE.md`, `domains/전문직/EDITING_GUIDE.md`,
`edit-policy.json`은 종전대로 제외하며 로컬 승인 위치에서 사용한다.

- 음성 보정: `DeepFilterNet3` + `Silero VAD` + `FFmpeg`. 소음 많음 = 풀 강도(감쇠 제한 없음),
  소음 적음 = 약한 강도(`atten_lim_db` 6~10dB + dry/wet). 음량은 통합 `-13.5~-13.0 LUFS`,
  True Peak `-1.0 dBTP` 이하, 클리핑 0.
- 컷편집: `faster-whisper` 단어 타임스탬프 + `rubberband`(음높이 고정). 어미 뒤 0.10~0.15초·
  첫음 앞 0.05~0.08초 보호, 0.12초 미만 초단기 컷 금지, 늘임어 1.4~1.6배.
- 검사: `editor/guide_check.py`(`LUFS_RANGE=(-13.5,-13.0)`, `TRUE_PEAK_MAX=-1.0`)와
  `editor/edit-guide.mjs`가 같은 범위를 하드 실패로 막는다.
- 코드에 아직 없는 항목(좌우 비대칭 패딩, 리듬 컷 상한)은 구현된 것처럼 말하지 않는다.

## 2026-11-13 채널별 직접 접수

원고작성은 PC가 직접 Slack에 접속하고 개발지시는 Mac이 직접 접수한다.
최신 설치·인수인계 기준은 auto-dev-agent/PC_DIRECT.md이며 중앙 RPC/SSH 방식은 대체됐다.

## 2026-11-12 원고작성 PC 전용 연결

원고작성 채널 C0C6JKKBCHH는 PC 전용이다. 구현·설정은 auto-dev-agent/PC_ROUTING.md를 따른다.
실제 기기 배포·등록·원고 생성은 별도 검증 대상이며, PC가 준비되지 않으면 Mac으로 폴백하지
않는다. 기존 담당 실행과 미확인 제출은 보존한다. 일반 기기 배정 규칙보다 이 채널 고정이 우선한다.

2026-11-12 맥북 코드 스냅샷. GitHub는 코드·절차의 기준 저장소이며 실행 서버가 아니다.

## 시작 순서
1. AGENTS.md의 최신 결정과 해당 기능의 지침·계획을 읽는다. 오래된 완료 기록을 현재 검증으로 취급하지 않는다.
2. auto-dev-agent/WORKFLOW_ROUTING.md에서 업무 유형의 기존 실행 경로를 선택한다.
3. 기존 담당 대화·작업·산출물을 확인하고 동일 작업을 중복 실행하지 않는다.
4. 원고는 content-pipeline 및 reel-writer, 레퍼런스는 reference-collector 및 script-extractor의 기존 절차·검증기를 따른다.
5. 영상은 영상편집기능/editor/README.txt의 기존 CLI를 사용하고, 편집·음성 기준은 `영상편집기능/CUT_EDITING_GUIDE.md`와 `영상편집기능/AUDIO_RESTORATION_GUIDE.md`를 먼저 따른다. 아래 비공유 자료가 준비되지 않으면 제작·검수 통과로 간주하지 않는다.
6. 실제 실행 환경, 사용 커밋, 수행한 검사와 미수행 단계를 결과에 기록한다. 게시·공유 등은 해당 요청의 승인 범위를 따른다.

## 이번 저장소에 포함한 범위
기존 원고·레퍼런스·추출·일정·자동화 코드와 절차 문서를 최신화하고 영상 editor 코드, 테스트, 패키지 명세를 추가했다. 기존 원격 이력은 보존했다.

## 의도적으로 제외한 자료
- 영상편집 가이드·템플릿·고객 스타일: 프로젝트의 Git 업로드 금지 지침을 따른다. EDIT_GUIDE.md, domains/전문직/EDITING_GUIDE.md 및 edit-policy.json, clients/와 템플릿·에셋은 기존 승인된 로컬 위치에서 사용한다.
- 고객 원본 영상·음성·대본·실행 기록·DB·큐·세션·인증값·브라우저 프로필·환경 설정.
- 모델·가상환경·node_modules·폰트·다운로드 자산·웹사이트·음성복제 vendor 및 별도 실험 결과.

## 실행 조건과 한계
- 일반 Python 모듈은 Python3, 영상 editor는 package-lock.json의 Node 의존성과 FFmpeg가 필요하다. ASR은 기존 추출기 requirements와 모델이 필요하다.
- 서비스 인증 및 운영 설정은 저장소 밖에서 개별 구성한다. 토큰이나 고객 자료를 Git에 추가하지 않는다.
- 영상 draft/assemble/delivery 검수는 제외한 가이드·정책·고객 스타일을 참조한다. GitHub clone만으로 완전한 편집 제작·전달이 되지 않는다. 누락 검수를 우회하거나 ready로 조작하지 않는다.
- 일부 코드에는 기존 Mac 실행 경로가 남아 있다. Windows/클라우드에서는 환경 경로·브라우저·서비스 접근과 실제 기능 시험을 별도로 확인한다.
- 기존 Slack GitHub 바인딩은 고정 커밋용이다. 원격 업데이트만으로 실행 중 작업이나 기존 바인딩을 자동 변경하지 않는다.

## 무결성 확인
`python3 -B device-setup/verify_source.py . --strict`
SOURCE_MANIFEST.json의 각 파일 해시를 검증한다. 이 검사는 기능 전체의 실행 성공이나 외부 서비스 인증을 보장하지 않는다.

## 2026-11-12 스냅샷 검증
- strict 소스 해시·허용목록 검사 및 인증값 형태 검사 통과. 패턴 검사는 모든 민감정보의 부재를 보증하지 않는다.
- Python 137개 문법 검사 통과. device-setup 27, 원고 72, Slack 업로드 모의 11, workflow context 8, queue wait 10개 테스트 통과.
- content-pipeline 212개 중 211개 통과, 1개는 제외한 로컬 config.json 의존으로 오류.
- script-extractor 40개 중 27개 통과, 13개는 제외한 notion_samples.json / notion_topic_samples.json 의존으로 오류.
- 영상 렌더·원격 업로드·실제 브라우저·Windows 실행은 이 사본에서 검증하지 않았다. 모든 테스트 통과나 운영 전환 완료를 뜻하지 않는다.
- 영상 Slack 모의 테스트의 가짜 인증값을 명백한 mock 문자열로 바꿨다. 기능 코드·운영 인증값은 바꾸지 않았다.
