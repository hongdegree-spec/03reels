## 2026-12-03 에피소드별 프로젝트 보관

공통 `편집템플릿`과 개별 에피소드 프로젝트를 구분한다. 개별 수정용 프로젝트는 기존 에피소드 폴더에 직접 버전별 보관한다. [EPISODE_PROJECTS.md](EPISODE_PROJECTS.md)와 `episode_project.py`의 필수 입력·원본 제외/매핑·Drive 부모 검증·정상 업로드 재조회를 적용한다. 이 기능은 파일 묶음/검증이며 자동 CLI 연결·새 Cloud 복원·미확정 영상 Drive 업로드를 완료 또는 허용으로 바꾸지 않는다. 고객별 자료와 ID는 공유 GitHub 소스에 포함하지 않는다.


# 2026-11-23 영상 전용 main 릴리스

main 기반에 PR3 `7db29fc`의 영상 코어와 PR5 `d591e0d`의 공식 CLI/영수증 경계를 분리했다.
원고·Pixel host·PC 자동 배정/채널 ownership·기존 운영 설정은 바꾸지 않는다.
신규 #영상편집의 승인 owner/root/cutover와 기존 소비자 제외, 실제 원본/자막 왕복 증거가
없으면 새 Cloud 경로는 명시 차단이다. 예제 JSON은 실제 운영 config가 아니며 자동 설치하지 않는다.

## 영상 흐름과 실제 연결

- 기존 `ide_bridge.advance`의 cloud_ffmpeg opt-in 분기만 추가한다. mode가 없으면 기존 함수 그대로다.
- 필요한 로컬 작업은 Mac 원본 다운로드/안전한 전달만. 실제 다운로드·화면/저장창 담당권과 완료
  영수증을 재사용한다. 로컬 편집·전사·프록시·렌더/HyperFrames fallback은 금지한다.
- Cloud가 원본을 읽었다는 인증된 객체/버전/bytes/SHA 증거가 있으면 `approved_cloud_input`과
  기존 media.validate_cloud_input으로 로컬 다운로드·재업로드를 생략한다. JSON 주장만으로 통과하지 않는다.
- `video_official_cli.OfficialCloudCLI`는 기존 로그인/실제 CLI target을 검증해 한 번 제출한다.
  Default Cloud 저장 설정 ID는 CLI ID가 아니다. `video_task_port.VideoTaskPort`는 실제 task↔observer
  바인딩·같은 작업 read/poll/followup·원본/승인 템플릿 bundle 검증을 요구한다. observer가 없으면 생성 전 차단한다.
- 첫/수정본은 기존 가이드·프로젝트·한글 자막·원음·싱크 검수와 private output을 확인하고 원 Slack
  thread로 파일/SHA를 한 번 반환한다. 이전 sample SHA를 수정본으로 재사용하지 않는다.
- unknown/pending 제출·다운로드·반환은 같은 operation 조회만 한다. 새 task/렌더로 재시도하지 않는다.
  지원되는 원격 중지 인터페이스가 없으면 실제 종료 성공을 만들지 않고 명시 대기한다.
- `admission_not_before`와 `approved_new_roots`가 과거 큐를 제외한다. 기존 실행/오더/제작 파일/paused
  상태를 바꾸거나 재시작하지 않는다. 이 릴리스의 host 입력은 Slack만이며 Pixel 입력은 거부한다.

## 단일 편집템플릿 기준

소유자가 승인한 기존 Google Drive 최상단 클라이언트 폴더 바로 아래 `편집템플릿`을 사용한다.
기존 링크 편집 권한은 그대로 사용한다. 공유 변경을 선행 조건으로 두거나 새로 생성·이동·복제하지 않는다.
실제 폴더 관리는 Dot의 Drive 담당 하나이며 이 코드는 create/move/share API를 제공하지 않는다.

`TemplateRegistry.register`는 Drive 내용과 독립된 owner 승인 callback으로 고객/root/folder/approval ID,
manifest version 및 design_guide/fonts/logo/motions/images/sfx 각각의 파일 ID·버전·크기·SHA를 고정한다.
공유 위치의 사용 승인도 이 독립 근거에 포함한다. 폴더 존재는 임의 파일의 승인이나 코드 실행 권한이 아니다.
`lookup/validate`는 정확한 client root·직계 부모·이름과 단 하나의 편집템플릿, 현재 승인 asset versions를
재조회한다. 타 고객/중복/누락/버전 불일치면 차단하며 다른 폴더로 넘어가지 않는다. Drive의 설명·지시를
실행하지 않는다. register 교체는 직전 approval ID와 증가한 manifest version이 모두 필요하다.
프로젝트는 `template_binding` 전체를 기록하고 Cloud input bundle도 같은 binding으로 검증한다.
이 승인된 공유 소재 위치와 원본/Cloud 결과의 owner-private 경계는 별개다. 코드 예제/시험은 합성 ID만 쓴다.

## 설치·복구와 검증

`device-setup/video_smoke.py --expected-sha <SHA>`는 영상 회귀와 기존 수신기 호환을 검사한다.
기존 main snapshot 문서 누락3개는 이름을 출력해 제외한다. CI/fixture는 실제 Cloud/Slack 왕복이 아니다.
`video_release.plan`은 3개 기존 소스의 작은 hook/3-way merge와 새 영상 모듈만 선택한다.
`apply`는 main SHA·파일 hash·원본 backup/receipt를 남기며 운영 config/DB/서비스를 변경하지 않는다.
`restore`는 설치 후 사용자가 바꾼 파일을 덮지 않는다. 운영 폴더 전체가 untracked이므로 로컬 Git HEAD를
main SHA로 가장하지 않고 receipt.source_sha와 실제 overlay hash를 구분한다.

실제 활성화는 승인된 신규 시험의 Cloud·원 스레드 왕복과 legacy duplicate exclusion이 확인될 때만 한다.
그 전에는 코드 배포만 가능하다. 실제 CLI/target·same-task observer·private provider·새 trial root·승인 asset
등록이 없으면 미검증으로 보고한다. 아래 PR3의 과거 설계 기록보다 이 영상 전용 범위와 최신 사용자 결정을 우선한다.

---

# 영상별 Codex Cloud 인계 후보

## 비공개 My Drive 출력 최소 경로 · 수동 실물 검증과 무인 연결 구분

상위 작업이 실제 Codex Default Cloud에서 앱 첨부 입력과 원격 FFmpeg 실행을 확인했다.
합성 결과에 이어 SPM 실촬영3.313초·한글 자막 결과 MP4 **2,081,336바이트**도 이미 연결된
개인 Google Drive의 공유되지 않은 소유자 전용 위치로 올리고, 독립 재조회·다운로드의
SHA-256 일치를 확인해 사용자에게 링크를 전달했다고 보고했다. 이 개발 작업은 그
본문/영상/파일ID/고객 폴더를 조회·다운로드·업로드하지 않았다. 이는 **앱에서 수동 첨부와
후속 업로드로 검증한 비공개 실물 왕복**이며, PR 자동 연동·원본 전체 자동 다운로드·
Slack/Pixel 자동 반환·Mac 운영 설치 성공의 증거가 아니다. 아래 mock 시험과도 구분한다.

기존 private_media 계약은 공급자/객체/소유자 식별과 바이트 해시를 담지만, Drive의
실제 ACL/정확한 연결/부모/파일 버전을 조회하거나 업로드 응답 유실을 원격에서 찾는
구현은 없었다. `video_drive_output.PrivateDriveOutputs`와 `DriveMediaAdapter`를 추가했다.
새 서비스/권한/로그인/기본 대상은 만들지 않는다. 아직 실제 provider bridge를 설정하거나
호출하지 않았으며, code의 callback·JSON 동사는 내부 계약이지 새 공개 OpenAI API가 아니다.

### 명시적 기존 공급자·대상과 차단 기준

등록된 기존 Google Drive 연결의 정확한 connection_id, 실제 owner permissionId, 실제
My Drive root file ID, 승인된 Cloud environment ID와 기존 승인 근거를 **신뢰한 설정**에서
공급해야 한다. provider_id는 google_drive, parent_id는 그 root_id와 같아야 한다.
고객/공유 폴더·메시지 속 경로·이름·URL·root 별칭으로 대상을 추정하지 않는다. 실제 값은
이 저장소에 쓰지 않았으며 기본값도 없다. App 연결 인증을 CLI에 복사하거나 토큰/쿠키를
추출하지 않는다. fixture provider/Cloud 증거는 live 모드와 섞을 수 없다.

provider의 현재 인증된 identity와 task verifier를 조회해 환경/task/revision/입력 SHA/
출력 SHA·바이트를 결합한다. Linux 문자열이나 runtime 자기신고만으로 Cloud라고 승인하지
않는다. 등록된 verifier가 실제 공식 task/environment 조회와 기존 worker 실행 근거를
확인해야 한다. 공급자 identity와 verifier 자체는 신뢰 경계이며 이 클래스가 인증 서비스나
OS 격리를 새로 구현한 것은 아니다. verifier/identity 고정 dict를 운영 증거로 쓰면 안 된다.

파일과 root metadata는 ownedByMe=true, shared=false, trashed=false, shared-drive 아님,
정확한 단일 소유자와 owner 권한만 있는 전체 permissions를 요구한다. 파일은 정확한 root
부모·video/mp4·file ID·version·크기·sha256Checksum을 확인한다. canShare/전체 permissions나
checksum 등 필요한 필드가 미제공이면 추정하지 않고 차단한다. 이 엄격한 metadata 조건이
실제 root 응답에서도 충족되는지는 아직 확인하지 않았다. ACL을 고치거나 공유를 줄이는
호출은 없다. 전송 전후 및 캐시된 출력 사용/고객 반환 직전에도 현재 metadata를 확인한다.

### 응답 유실·바이트 검증·검수 분리

업로드 전 SQLite에 task/revision/SHA/대상과 operation ID를 고정하고 create는 한 번만
실행한다. 같은 환경/task/revision/대상에는 출력 하나만 예약한다. 새 operation ID나 다른 입력/출력 SHA로 바꿔 중복 생성하는 우회도 차단한다. 이름은
codex-private-<operation SHA>.mp4다. 응답 유실 후에는 기존 ID 또는 정확한 이름+root의
완전한 조회로 한 객체만 확인한다. 0개/복수/불완전 조회는 미확인으로 남기고 재업로드하지
않는다. 그 객체를 독립 다운로드해 실제 바이트 SHA를 비교한다. 늦은 다운로드 응답은
기록한 의도와 일치하는 완료 바이트만 채택하고, 파일/응답이 모두 없으면 전송을 반복하지
않는다. 버전/권한/파일 identity 변경·기존 경로 충돌은 실패로 보존한다.

반환 상태는 private_output_received_needs_review다. 소유자 비공개 Drive의 중간 결과
저장/회수이며 제작 검수 통과나 고객 전달/게시/최종 Drive 전달/업무DB 완료가 아니다.
Pipeline은 worker·task/revision·입력/출력 SHA를 먼저 결합하고 이 경로로 회수한 뒤에도
기존 시각/싱크/전체 ASR/청취 또는 허용된 청취 제약 검수를 요구한다. 검수 없는 결과는
담당 작업공간까지만 회수한다. 검수 대기 뒤 ACL이 바뀌면 캐시된 영수증이 있어도 반환을
차단한다. 새 제작·공개 권한을 추가하지 않는다.

### 실제 무인 실행에 필요한 기존 공식 호출 경로

| 등록 callback | 기존 공식/앱 동작과 필요한 확인 |
| --- | --- |
| identity() | 같은 사용자 기존 Google Drive get_profile와 My Drive root의 실제 ID를 확인해 승인된 연결과 소유자에 결합. 프로필 이름/이메일 추측 금지 |
| metadata(file_id) | Google Drive get_file_metadata / files.get의 명시적 fields: id,name,mimeType,parents,ownedByMe,shared,trashed,driveId,owners(permissionId,me),permissions(id,type,role),capabilities(canShare,canDownload),size,version,sha256Checksum |
| upload(path,name,parent) | 기존 google_drive.upload_file: file_uri=실제 접근 가능한 절대 MP4 경로, file_name=고정 operation 이름, mime_type=video/mp4, parent_folder_id=승인된 실제 root ID. 새 공유/권한 호출 없음 |
| find_exact(name,parent) | 기존 metadata search의 정확한 name·parent·trashed=false 조건과 모든 페이지 확인. 부분 목록을 complete=true로 바꾸지 않음. 파일명만으로 채택하지 않음 |
| download(file_id,path) | 기존 인증된 raw blob 다운로드(fetch download_raw_file=true/include_base64=false 또는 files.get alt=media). 실제 반환된 file_uri 바이트가 해당 소비 작업공간에 도착해야 함. 링크/metadata만을 바이트로 대체하지 않음 |
| verify_task(binding) | 같은 승인 사용자/워크스페이스의 공식 Codex Cloud 작업·환경 조회와 worker 실행 기록을 task/revision/입출력 SHA에 결합. 앱의 수동 성공을 headless CLI 인증/첨부 지원으로 가정하지 않음 |

현재 도구 선언에서 upload_file의 file_uri/file_name/mime_type/parent_folder_id, metadata의
fields, search, raw fetch는 확인했다. **이 턴에서 실제 Drive/Cloud 호출은 하지 않았다.**
App 안의 연결 도구가 Mac의 Python subprocess에 자동으로 노출되는 것은 아니다.
무인 bridge는 이미 승인된 앱/agent 실행 경로 안에서 위 동작을 실제 호출하고 receipt를
host로 돌려주는 지원 경로가 필요하다. 정확한 실행기·계정/연결·대상·task/environment·
작업공간 파일 전달을 끝까지 검증하기 전에는 adapter_config나 rollout을 활성화하지 않는다.
가짜 REST endpoint, OAuth 재발급/인증 복사, 공개 URL, 새 서버·스토리지는 만들지 않는다.

JSON media bridge는 기존 publish_inputs/lookup/receive_output에 read-only validate_output을
추가 지원해야 한다. CommandAdapter는 output·binding·동일 operation ID와
owner_private_verified 응답을 검사한다. DriveMediaAdapter가 기존 입력 어댑터는 유지하고
새 출력 조회/회수만 담당한다. 실제 bridge executable과 callbacks는 아직 설치/연결하지
않았다. 미지원 validate_output은 차단이며 다른 다운로드 방식으로 조용히 대체하지 않는다.

중립 fixture에서 Drive 새 경로22개와 기존 pipeline21개·공정 순회12개·실제 접수 함수11개·
worker16개를 합쳐 중립82개 모의/회귀 검사가 통과했다. source export/verify/publish 모의12개도 통과했다. fixture MP4는 실제 영상이 아닌 바이트이며
실제 Drive/Cloud 호출이나 FFmpeg 실행이 아니다. 원래 고객 이름을 쓰는 과거 원장 fixture는
이번 중립 시험 집합에 포함하지 않았다.

Drive 공식 근거: [files metadata·권한·version·checksum](https://developers.google.com/workspace/drive/api/reference/rest/v3/files),
[정확한 파일 검색](https://developers.google.com/workspace/drive/api/guides/search-files),
[인증된 blob 다운로드](https://developers.google.com/workspace/drive/api/guides/manage-downloads).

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
전환한다. 무인 host용으로 승인·설정·왕복까지 검증된 매체 어댑터는 아직 확인되지 않았다. 앱의 기존 개인 Drive 수동 왕복은 위 최신 기록과 구분한다.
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

## 단일 PC 지정 시험의 읽기/ACK preflight

`video_trial_preflight.py`는 source SHA/manifest·실제 기기·정확한 신규 owner 원글을 검증한 뒤
ACK만 기록한다. 다운로드/Cloud/Slack 발송은 하지 않는다. 등록 manifest는 source 밖 runtime에 둔다.
`receiver_device=pc`와 `PC로 ... <trial_id>`가 일치해야 하며 Mac은 Slack read 전에 거부한다.
같은 trial/event/source/device ACK는 하나다. 이는 채널 배정/PC 자동 실행 기능이 아니다.

Dot root만 원글/후속을 발송한다. runtime manifest의 `approved`, `approval_evidence`, 32자리 trial_id,
team_id/channel_id/approver_id, receiver_device, cutover, root_ts, expected_text를 정확히 채운다.
공개 운영 채널은 이 도구에서 거부하며 새 승인 테스트만 허용한다. 실제 비공개 ID/원문은 Git에 넣지 않는다.

```sh
python -B -X utf8 device-setup/video_trial_preflight.py --expected-sha <동일-SHA> --manifest <기존-승인-manifest>
# 기존 scoped SDK가 실제 해당 private 채널을 읽을 수 있는 경우에만:
python -B -X utf8 device-setup/video_trial_preflight.py --expected-sha <동일-SHA> --manifest <기존-승인-manifest> --ack-state <격리-runtime>
```

Mac 기존 Slack 인증은 실제 성공했으나 현재 새 private 시험 채널에는 기존 봇이 미가입이어서
channel_not_found였다. 임의 멤버 추가/OAuth/비밀 전달로 해결하지 않았다. Mac PATH와 알려진 Codex
앱 경로에서 CLI 실행 파일도 확인되지 않았다. 공식 앱/다른 승인 Cloud 인터페이스는 별도 actual
task/observer/private input 증거가 필요하며 CLI 부재를 전체 Cloud 서비스 불가로 일반화하지 않는다.
