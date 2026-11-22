# 영상별 Codex Cloud 인계 후보

이 코드는 운영 전환 전의 소스 검토용 후보다. 운영 Mac 설정·큐·기존 작업을 변경하지
않는다. 실제 고객 컷 원격 렌더와 MP4 회수가 검증되지 않아 활성화하면 안 된다.

## 요구 흐름과 재사용

기존 Slack 접수와 픽셀 인증 접수 → 같은 영상의 명시적 오더/파일 매핑 → 연결 가능한
Mac의 정상 원본 다운로드 → 영상별 Codex Cloud 작업 → 원격 FFmpeg와 기존 제작 검수
→ 해당 지시의 원래 Slack 스레드/픽셀 반환 순서다. PC는 정상 다운로드 증거가 있는
경우만 후보이며 Windows 테스트나 강제 배정을 추가하지 않는다.

로컬 무거운 작업은 원본 다운로드로 제한한다. 로컬 ASR·프록시·전체 디코딩·편집·렌더와
HyperFrames, 로컬 편집 fallback은 금지한다. 상태 조회·전송·경량 메타데이터 확인은
허용한다. 기존 원본/전사/편집 체크포인트를 재사용하고 큰 원본을 반복 해시하지 않는다.
현재 `download_assets.py`는 완료 파일 검증/인계 기능이며 버튼·네이티브 저장창을 끝까지
자동 처리하는 공통 기능은 아직 없다. 과거 특정 오더의 정상 UI 저장 성공과 구분한다.

`headless_codex.start`에 `video_execution.mode=cloud_ffmpeg`인 영상 route만 정책을
붙이는 hook을 추가했다. 이는 모델 지침이며 OS/도구 강제 격리가 아니다. 설정 예시는
문서 설명이며 운영 설정에 적용하지 않았다. GitHub main에는 아직 픽셀 운영 코드와
최신 Mac 전용 실행 변경이 없어 이 후보를 운영 파일 전체 교체에 사용하면 안 된다.

## 상태 계약

`video_cloud.Ledger`는 별도 로컬 SQLite에 고객ID/기존 영상ID/오더ID, 원문/실제 발신자,
접수ID, revision, 반환처, 원격 task ID, 표시 제목 확인 근거와 실행 의도를 묶는다.
기존 운영 큐 DB를 직접 쓰지 않는다. 동일 이벤트의 다른 내용은 거부한다. 같은 영상의
후속은 기존 원격 task를 사용한다. 다른 영상은 별도 task이며 중단/보류/실행/미확인
기존 작업을 자동 인계하지 않는다.

외부 실행은 `claim` 성공 후 `preflight`를 다시 통과한 한 번만 수행하고, 실제 대상
재조회 근거를 `acknowledge`에 준다. 이전 실행/미확인 제출은 자동 재시도하지 않는다.
이후 지시가 도착하면 낡은 preflight/검수/전달을 차단하고 늦은 영수증은 근거로만
보존한다. 제출 실패/접근 차단은 실제 응답을 보존하고 새 작업 생성으로 복구하지 않는다.
동일 부모 직렬화와 정상 중단/통합은 기존 호스트 책임이며 이 모듈은 프로세스를 죽이지
않는다. 실제 원격 turn의 정상 종료 확인 전 followup을 허용하지 않는다.

원본 다운로드는 정확한 Drive 파일/부모ID·기존 고객/영상/오더·목적지·기기·조회 근거에
묶고 한 원장에 저장창 의도 하나만 허용한다. 완료 파일 경로·크기·SHA·파일 identity를
기존 검증기로 확인한 영수증을 받는다. 이 모듈은 SHA를 자체 계산하거나 원본을
디코딩하지 않는다. 완료 원본 재사용은 inode/크기/mtime/ctime 변경을 경량 확인하며,
변경됐으면 기존 검증기로 되돌린다. 이 identity는 원격 전송 후 SHA 검증을 대체하지 않는다.

입출력은 비공개 Library 파일ID/버전/크기/SHA로 고정한다. 원격 결과는 task/원본 바인딩,
실제 FFmpeg/원격 환경/로컬 렌더0/HyperFrames0, 기존 guide 보고서, 시각/싱크와 전체 음성
ASR 근거가 있어야 전달 준비로 기록한다. 직접 청취 제약은 기존 `review_ready_with_limits`
조건과 제약 설명을 보존한다. 최종 확정·Drive 업로드·게시·업무DB 완료 권한을 추가하지 않는다.

```sh
python3 -B auto-dev-agent/video_cloud.py --database /absolute/private/handoff.sqlite3 intake < verified-request.json
python3 -B auto-dev-agent/video_cloud.py --database /absolute/private/handoff.sqlite3 claim < verified-action.json
python3 -B auto-dev-agent/video_cloud.py --database /absolute/private/handoff.sqlite3 preflight < action-id.json
python3 -B auto-dev-agent/video_cloud.py --database /absolute/private/handoff.sqlite3 acknowledge < actual-receipt.json
```

원장은 외부 서비스 호출기가 아니다. 정상 접수→원장→도구 제출/조회→결과 반환을 연결하는
운영 어댑터와 원격 FFmpeg 공용 제작 진입점은 아직 미완성이다. 가상 API나 새로운 인증을
만들지 않았다. 필수 검수 근거의 진위는 기존 실행기가 검증해야 하며 문자열 필드의 존재로
검수를 수행했다고 판단하지 않는다.

## 2026-11-22 실제 확인과 차단

- GitHub main은 c3d851e0a37c1334314beea7f86ba7bea693e458. 운영 Mac은 unborn Git,
  원격 없음이며 공유 소스56파일이 다르고11파일이 없다. 사용자 변경은 복사하지 않았다.
  `.agents/skills`와 운영 `WORKFLOW_INDEX.md`는 없어 공유 checkout의 색인을 확인했다.
- 공식 도구의 환경 목록은 runnable이지만 create는 unavailable로 거절했다. 같은 계정의
  정상 웹 UI에서 별도 Cloud 작업이 실제 기동했고 제목은 정식 rename 후 read로 확인했다.
  원격 Linux 6.18.57 x86_64와 FFmpeg 7.1.5는 실행 출력으로 확인했다.
- 기존 실제 촬영본 파생49파일 ZIP의 출처·크기·해시를 확인해 비공개 Library에 저장했다.
  하지만 원격 작업에는 Library materialize 도구/스킬이 없고 workspace에 입력도 없었다.
  따라서 고객 컷 렌더·자막/싱크 검수·MP4 회수는 미실행이다.
- 기존 Chrome 고객 원본 저장창은 보존했다. 브라우저 파일 선택 단계에서 native UI가
  해당 기존 저장창을 보여 새로 조작하지 않았다. 이후 탭은 Debugger unattached였다.
  파일 URL 설정·인증·외부 공유 변경, 로컬 렌더, 고객 스레드 테스트 전송은 없다.

다음 검증은 같은 비공개 시험 task의 지원된 입력 배치·출력 회수 경로부터 해결해야 한다.
새 Cloud 작업 반복 생성이나 공개 저장소/공유 링크로 대체하지 않는다. 실제 전체 성공과
검토 뒤에만 기존 Mac의 최신 파일 위에 최소 변경으로 적용한다. 자동 배포 절차는 확인되지
않았고 `publish_source.py`는 빈 저장소 최초 게시용이라 이번 갱신에 사용하지 않는다.

공식 문서: https://developers.openai.com/codex/cloud 및
https://developers.openai.com/codex/developer-commands . 문서의 명령 지원과 실제 파일 입출력
성공은 구분한다. 설치 CLI cloud exec에는 제목/파일 첨부/바이너리 export 옵션이 없다.

## 검증

`python3 -B -m unittest test_video_cloud -v` (auto-dev-agent에서 실행): 접수/태스크/출력 충돌,
재시작·동시 claim·미확인 제출·같은 영상 후속·최신 지시·중지·파일 경로/identity·저장창
중첩·Mac 우선/미검증 PC 배제·Slack/픽셀 입력 fixture·실제 worker prompt hook을 검사한다.
모의 영수증/기기/반환처이며 실제 Windows/Slack/픽셀 첨부 성공 검증은 아니다.

기존 headless 검사22개 중21개 통과,1개는 공유 소스에서 의도적으로 제외한 영상
AGENTS.md/고객 가이드가 없어 실패했다. 검사를 삭제하거나 가이드를 Git에 넣지 않는다.
