# 영상별 Codex Cloud 인계 후보

## 실제 접수 함수 연결 검증 · 2026-11-22 후속

이전 fixture가 앞선 행을 직접 reported로 바꿨던 빈틈을 제거했다. Slack은 기존
`slack_dev.poll → Store.accept/ack`에서, Pixel은 운영 소스의 기존 `pixel_office.enqueue`
(변경 없이 포함)에서 시작한다. 새 통합 fixture는 Store 상태·meta를 직접 삽입/변경하지
않는다. 기존 fair-queue 후속 시험도 직접 reported 변경을 제거했다.

주문 신뢰 경계는 운영자 설정이다. Slack은 `video_execution.orders[원 parent]`의 이미
알려진 범위를 사용한다. Pixel 새 업무의 synthetic parent를 Slack으로 조회하지 않으며,
`pixel_orders[최초 request_id] → orders[이미 알려진 주문 키]` 또는 명시적 parent 설정만
허용한다. 최초 binding을 host meta `video_cloud_order:<parent>`에 고정해 이후 답글은
같은 범위·파일·로컬 목적지·Cloud 원장을 상속한다. Pixel receipt 매핑으로 부모를 바꿀
때 scope/asset의 order_id만 실제 synthetic parent로 맞춘다. 원문 JSON/경로/task_id,
UI의 임의 고객명/제목, 후속 receipt로 새 주문 범위나 기존 Cloud task를 추측하지 않는다.
최초 승인 매핑이 없는 새 Pixel 업무는 차단한다. 자동 주문 검색/승인 UI를 추가하지 않았다.

영상 route의 `followup_policy: interrupt_and_merge`에서만, 확인된 approver의 접수 완료
답글까지 같은 부모 queued 원문·발신자·순서를 통합한다. 다른 참여자 원문도 중간에
포함하지만 봇/미접수/발신자 미확인/미확인 별도 담당 실행은 추정하지 않는다. 앞선
행은 superseded로 남기며 원격 종료나 업무 완료로 표시하지 않는다. Pipeline이 기존
원장 task를 read → 필요 시 정상 request_stop → 실제 completed/stopped 재조회한 뒤에만
followup한다. 동일 원본은 완료 영수증/identity로 재사용한다. 새 답글/중지가 어댑터 응답
중 접수돼도 이전 revision의 회수·전달과 cancelled 행의 queued 복원을 막는다. Pixel
나노초 ID는 Decimal로 비교해 현재 Unix timestamp의 REAL 정밀도 손실을 피한다.

Slack 후속은 원 Slack parent에 보고/반환하고, Pixel 후속은 그 접수의 Reports와 receipt에
보고/반환한다. 알려진 Slack 주문에 Pixel 후속을 접수한 경우도 새 Slack 스레드를 만들지
않는다. Pixel enqueue는 기존 인증 완료 caller 내부 경계다. 이번 시험은 HTTP/UI의
세션·접근 제어·office_workspace.submit 전체를 실행한 검증이 아니며 운영 API 설정도
변경하지 않았다. 기존 Pixel stop_pending 로직만 Store에 재사용했다. 정확한 중지의
낡은 결과 차단/비재개를 시험했으며 실제 Cloud stop API의 종료를 증명하지 않는다.

최초 세 통합 시험은 수정 전 모두 실패했다. 수정 후 실제 poll/enqueue/advance 함수와
모의 외부 어댑터로 동일 task 후속·원본 재사용·별도 B 주문 접수·stale revision 차단·
원격 종료 대기·승인 없는 매핑 차단·혼합 발신자·중지 중 응답·나노초 경계를 검사했다.
접수11개·공정 순회12개·pipeline21개·원장23개·worker16개 총83개가 통과했다.
일반 Slack/IDE/headless115개 중112개 통과, 기존과 같은 지침 제외2개/예약 조회 차이1개는
실패했다. 테스트의 MP4는 fixture 바이트이며 승인된 비공개 매체·실제 촬영본/자막·원격 ASR·
실제 Cloud 병렬 렌더·고객 반환 검증은 계속 별도다. 운영 Mac/main/Slack/Cloud/권한은
변경하지 않았다.

## 독립 영상의 제한된 공정 순회

수정 전 `rows[0]`만 처리해 A가 원격 실행 중·제작 검수 대기·오더 미연결이면 별도 B가
접수되지 않는 세 경로를 fixture로 먼저 재현했다. 호스트는 기존 eligible/FIFO 큐에서
부모별 첫 지시를 고른 뒤 한 tick에 기본8개, 설정 `review_limit`1~32개를 검토한다.
이는 순회 창이며 전체 Cloud 동시 실행 수 상한이 아니다. cursor를 각 방문 전에 기존
host meta에 저장해 재시작·차단·부모 제거 뒤에도 뒤쪽 주문을 검토한다.

같은 부모는 한 번만 방문하고 원래 담당권·접수 미확인·최신 후속 병합 가드를 유지한다.
Cloud 전용 접수 통합기가 본인 후속까지 앞선 queued 지시를 superseded로 보존하고
같은 영상 후속을 기존 task에 보낸다. superseded는 완료나 원격 종료 확인이 아니다. 한 부모의 미연결/잘못된 설정은 다른 부모를 멈추지 않는다. 기존 실행도 원래
경로로 관찰하면서 다른 부모의 접수는 진행한다. 결과의 `updates`는 부모별 상태,
`checked_parents`와 `unvisited_parents`는 이번 순회 범위를 뜻하며 전체 업무 완료 수가 아니다.

다운로드·저장창 의도는 검증된 기기 ID별로 한 개만 예약한다. 같은 기기의 미확인
다운로드는 재클릭하거나 다른 영상 저장창과 겹치지 않는다. 완료 영수증 확인 후만
예약을 해제한다. 이전 단일 dialog 스키마의 예약도 보존하며, 기존 소유 기기가
불명확하면 모든 새 다운로드를 차단한다. 다른 기기 ID의 독립성을 모의 검증했으며
실제 Mac/PC/브라우저의 병렬 다운로드를 시험한 것은 아니다.

순회·기기 예약·중복/재시작 검증은 fixture다. 실제 여러 영상의 Cloud 동시 접수·렌더·
매체 왕복 성공과 구분한다. 운영 설정·실물 Slack/Cloud 작업·매체 권한은 변경하지 않았다.

수정 전 세 차단 fixture는 모두 실패했고, 수정 후 대기열12개·pipeline21개·원장23개·
worker16개 총72개가 통과했다. 일반 IDE/headless91개 중88개가 통과했으며 나머지3개는
변경 전에도 재현된 지침 파일 제외2개와 예약 조회 idle/blocked 차이1개다.

## 샘플 SFX 검수 경계·실패 보고서 수정

짧은 샘플은 실제 출력 `frames/fps`를 종료 시각으로 삼아 `[0, frames/fps)`의 큐만
`sample-sfx-cues.json`에 파생한다. 종료 시각과 같은 cue는 제외하며, epsilon/프레임
반올림으로 경계를 넓히지 않는다. 유효한 큐가 모두 샘플 밖이면 명시적 `[]`다.
전체 렌더(전체 길이와 같은 명시적 sample 포함)는 원본 큐 파일을 그대로 검사한다.
원본 누락을 빈 큐로 대체하지 않으며 기존 guide_check의 미검수 차단을 유지한다.

큐가 ZIP에 존재하더라도 manifest에 고정된 크기·SHA/identity가 없으면 사용하지 않는다.
파생 큐도 기존 validate_cues 검증을 거쳐 저장하고, 검사에 사용한 범위·큐 SHA를
`automatic-guide-status.json`에 남긴다. `automatic-guide.json`에는 checker 종료2의
`pass:false`와 종료1의 구조화 오류를 그대로 보존한다. 실패 시 stderr/exit code와
실패 상태도 저장하고 worker 성공 영수증과 고객 반환을 만들지 않는다.

이 worker 검증은 **이미 준비된 컷·PNG 자막·mix 패키지를 소비하는 검증**이다. 원본
촬영본을 원격에서 ASR하고 테이크를 선정해 조립하는 검증과 서로 다르며, 준비 패키지
fixture 통과를 원본 원격 ASR·조립 성공으로 표현하지 않는다. 이번 수정도 실제 고객
렌더·매체 왕복·운영 적용은 수행하지 않았다.

## 2026-11-22 후속 구현 · 같은 PR 검토 변경

상태 원장에 실제 호스트/worker 진입점과 JSON 어댑터 호출 경로를 연결했다. 운영 설정은
적용하지 않았다. 실제 원본·한글 자막 영상의 비공개 Cloud 왕복과 검토가 끝나야 운영을
전환한다. 현재 기록에서 승인·설정·왕복까지 검증된 매체 저장소는 확인되지 않았다.
기존 고객 Cloud 작업과 Slack 스레드는 이 후속 개발에서 조회/수정/재실행하지 않았다.

### 구현된 코드 경로

`ide_bridge.advance`의 opt-in 영상 분기 → `video_cloud_pipeline.advance_host`가 기존 Store의
acked·실제 발신자·원 parent·픽셀 영수증을 확인 → `Pipeline.tick`이 완료 원본·비공개
입력·원격 작업·출력 회수·원래 반환처를 연결한다. 기존 담당 실행은 원래 `_advance`에서
관찰하고 담당권을 옮기지 않는다. 새로 접수된 같은 부모 후속은 Cloud 전용 통합 경로가 발신자·원문·순서를 보존하며,
같은 원격 task의 정상 종료 확인 전 후속 실행과 낡은 결과 전달을 차단한다.

원격 후속은 같은 task의 현재 turn을 조회하고, 살아 있으면 task를 지정한 정상 중단
요청 후 실제 종료를 재조회한다. 정상 종료 확인 전 followup을 보내지 않는다. 원격
중단 API 자체의 실제 지원은 설정된 Cloud 어댑터가 확인해야 한다. 프로세스 강제 종료나
다른 task 중단은 없다.

각 부작용은 호출 전 SQLite에 operation ID와 불변 요청을 기록한다. 응답이 사라지면
어댑터의 `lookup(operation_id)`로 동일 영수증만 회수하며 호출을 재실행하지 않는다.
이미 받은 원본과 변경 없는 비공개 입력은 새 revision에서도 재사용한다. 원격 poll은
한 tick에 한 번이며 대기 루프나 사용자 ‘이어가’ 질문을 만들지 않는다.

`영상편집기능/editor/cloud_ffmpeg.py`는 비공개 입력 ZIP SHA와 안전한 압축 해제, 기존
`cuts.json`·원본 바인딩·씬의 PNG 자막 타이밍·전체 mix를 읽는 Linux worker다. 기존
오더별 FFmpeg 스크립트의 컷별 합성/concat/mux와 1프레임 말끝 여유를 재사용했다.
지원 범위는1080×1920/30fps의 준비된 컷·전체 화면 PNG·기존0.10초 opening zoom이다.
임의 HTML/GSAP/직접 글자 렌더러가 아니며 미지원 레이아웃/모션을 거부한다. raw 원본의
ASR·테이크 선정·기존 draft/assemble은 먼저 원격 담당이 기존 절차로 수행해야 한다.
이 단계의 일반 Linux 호환·실촬영 검증까지 완료됐다고 주장하지 않는다.

worker는 FFmpeg/FFprobe/기존 `guide_check.py`만 실행한다. 네이티브 Mac/Windows에서는 바이너리
실행 전에 거부한다. Linux라는 사실은 Codex Cloud 증명이 아니며 task provenance는
인증된 Cloud 어댑터의 실제 조회 근거와 결합해야 한다. 자동 측정 뒤 worker의 결정은
항상 `needs_review`다. 시각·싱크·전체 음성 ASR·직접 청취를 수행했다고 만들지 않는다.

회수는 task/revision/입출력 SHA를 대조한 새 경로에만 쓰며 같은 출력의 검사 결과를
재사용한다. 필수 제작 검수가 없어도 MP4를 담당 작업공간까지 회수해 `continue`로
남길 수 있지만 고객에게 반환하지 않는다. 검수가 갖춰진 출력만 기존 Slack uploader
또는 기존 픽셀 결과 callback으로 반환한다. Slack uploader의 새 선택적
`expected_sha256`는 실제 전송용으로 동결한 사본이 검수 출력과 다르면 업로드 전에
차단한다. 기존 호출과 중복/응답 미확인 보호는 유지한다.

### 실제 서비스 어댑터 계약과 미연결 범위

`CommandAdapter`는 기존에 승인된 로컬 실행 파일을 shell 없이 JSON stdin/stdout으로
호출한다. 부모의 Slack/API 토큰을 환경변수로 전달하거나 인증을 추출하지 않는다.
기본 실행 파일·URL·스토리지·인증은 없다. 설정되지 않으면 다운로드 전에 차단한다.
capabilities와 rollout 영수증은 운영자가 실제 검증해 공급하는 계약이지 OS 보안 격리나
독립 인증 증명이 아니다. 모델 지침만으로 로컬 금지를 보안 보장이라 주장하지 않는다.

| 어댑터 | 요청 | 실제 제공자가 보장할 것 |
| --- | --- | --- |
| download | download / lookup | 정확한 오더·파일·목적지, 기존 다운로드/저장창 재조회, 버튼·경로·완료 확인, CPU95% load/디스크20GiB, 완료 영수증 |
| media | publish_inputs / receive_output / lookup | 같은 소유자의 이미 승인된 비공개 매체, 불변 버전·크기·SHA, 입력 배치와 출력 회수 양방향 |
| cloud | submit / read / poll / request_stop / followup / lookup | 공식 지원 경로, 실제 task ID·한국어 제목·원격 runtime, 동일 작업 정상 중단/후속, worker 결과와 검수 근거 |
| returns | return / lookup | 기존 Slack uploader 또는 픽셀 host 결과 연결, 원래 접수의 정확한 첨부와 재조회 |

위 요청 이름은 **내부 어댑터 계약**이며 Codex/OpenAI의 새 공개 API 이름이 아니다.
현재 설치된 운영 어댑터가 이 계약을 지원한다고 확인한 것은 아니다. 특히 로컬 다운로드
버튼/저장창 자동화 제공자와 실제 양방향 매체/Cloud 제공자는 아직 연결되지 않았다.
`ExistingReturnAdapter`는 기존 업로더/픽셀 callback을 재사용하는 코드이며 실제 고객
전송은 실행하지 않았다.

입출력 식별은 기존 Library ID/버전 계약 또는 `kind: private_media`, `provider_id`,
`object_id`, `owner_id`, `access: owner_private`, 정수 version·name·bytes·sha256으로
전달한다. signed URL/자격증명을 상태 원장에 저장하지 않는다. media 어댑터는
private_input/private_output/same_owner와 실제 확인 evidence를 모두 제공해야 한다.
fixture 검증 어댑터는 live 경로에 혼용할 수 없다.

```sh
# 기존 인증 접수기가 만든 request/plan만 입력. 어댑터 설정이 없으면 차단 결과만 반환.
python3 -B auto-dev-agent/video_cloud_pipeline.py --database /private/handoff.sqlite3 --work-root /private/results < accepted-packet.json
# Cloud가 비공개 입력 ZIP을 실제 배치한 뒤에만 원격에서 실행:
python3 -B 영상편집기능/editor/cloud_ffmpeg.py /workspace/input.zip /workspace/output/new-run --task-id ACTUAL_TASK_ID --operation-id ACTUAL_OPERATION_SHA256 --input-sha256 ACTUAL_INPUT_SHA256 --revision 1 --sample-seconds 6
```

### 필요한 최소 매체 연결 결정

기존 기록의 성공은 소유자 Library 저장까지다. 원격 세션에는 import 도구가 없었고,
완료된 비공개 입력/출력 경로는 확인되지 않았다. 새 인증·공개 링크·유료 저장소를
설정하지 않았다. GCS/OIDC를 포함한 기존 승인 저장소 설정 기록도 이번 범위에서
찾지 못했으므로 무해한 파일 왕복 시험조차 실행하지 않았다.

공식 Cloud 환경 문서는 Advanced → OIDC에서 연결한 신뢰 관계로 짧은 자격증명을
발급하며 `gcloud`/Cloud Storage의 객체 읽기·업로드(이어올리기 포함)를 지원한다고
설명한다. 개인 계정 권한은 Cloud identity로 자동 이전되지 않는다.
[공식 OIDC 지원 범위](https://learn.chatgpt.com/docs/environments/cloud-environments#access-cloud-resources-with-oidc).

사람이 결정할 최소 범위는 **사용할 소유자 비공개 매체 경로, 입력 읽기·출력 쓰기
범위, Mac과 Cloud의 정상 인가된 접근 방법**이다. 기존 승인·설정이 확인되면 비민감
파일의 양방향 전송과 거부해야 할 범위를 먼저 시험하고, 이후 실제 원본·자막 샘플을
같은 권한 안에서 시험한다. 새 OIDC 신뢰·저장소·비용·환경 publish가 필요하면 별도
명시적 결정이 필요하다. 이 문서는 해당 변경이나 새 Cloud task 생성 승인이 아니다.

### 후속 검증의 의미

실제 Python worker·기존 Store/host 진입점·JSON subprocess 어댑터를 fixture로 연결했다.
픽셀/Slack 각각 완료·재시작·중복·응답 유실 후 조회·원격 작업 진행·같은 task 후속·정상
중단 대기·검수 전 회수·잘못된 출력/낡은 revision·어댑터 부재·기존 담당 보존을 검사한다.
fixture의 MP4 바이트는 실제 영상이 아니며 worker의 media command 실행도 stub이다.
실제 Mac FFmpeg 실행은0회다. 원본·한글 자막 실물 왕복/Windows/고객 전송/운영 적용은
여전히 미검증이다. 아래 초기 기록은 이력이며 어댑터 코드 미구현 설명은 위 후속 상태로
대체한다. 기존 headless 실패1건은 변경 전 c3d851e에서도 동일 누락으로 재현했다.

후속 최종 검사: 원장/실제 host 진입/JSON subprocess/worker control fixture50개,
기존 Slack uploader 회귀·동결 출력 SHA 검사12개, 소스 export/검증/게시 모의12개 통과.
strict source239파일·문법·diff 검사 통과. 추가 기존 IDE 회귀69개 중67개 통과,
영상 지침 누락1개와 예약 조회 idle/blocked 차이1개는 변경 전 c3d851e에서 동일 재현됐다.
신규 기능 실패를 기존 실패로 숨기거나 검사/가이드를 삭제하지 않았다.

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
