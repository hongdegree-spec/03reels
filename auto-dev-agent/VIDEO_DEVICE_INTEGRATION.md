# PR #3 × #4 영상 다운로드 경계 통합 — 비고객 fixture 초안

## 고정한 소스와 금지 범위

- PR #3: `893fbc7720b6f253615fd7f9d468c7166d0ea1ca`.
- PR #4: `6e0cff8eb6c4db33b7b6f051f9844728d5dca607`.
- 기준 main: `c3d851e0a37c1334314beea7f86ba7bea693e458`.
- 별도 `03reels-video-device-integration` / `codex/video-device-integration-fixture-20261122`에서만 작성한다. 기존 두 PR/브랜치와 운영에는 쓰지 않으며 별도 PR도 게시하지 않는다. 진행 중 provider 변경을 기다리거나 가져오지 않는다.
- 사용자 이력상 SPM 실촬영의 수동 Codex Cloud→소유자 비공개 Drive MP4 왕복은 확인되었다. 이는 이 fixture의 실제 provider/기기 배정/UI 연결 검증을 대신하지 않는다. 해당 고객 파일은 열지 않는다.
- 렌더/FFmpeg/Cloud task·Slack/Pixel 실제 쓰기·외부 전송·새 서비스/권한·고객/꽃나음 자료는 호출하지 않는다. 모든 장치는 가짜 어댑터이고 결과 바이트도 비미디어 fixture다.

## 실제 단절과 병합 제약

PR #4 `device_dispatch.result_value`는 결과를 state/summary/verification/question 네 필드로 축약한다. `finish`와 WorkerJournal이 이 함수를 사용하므로 다운로드 객체/해시는 사라진다. 이어 `Ledger.deliver`→`device_route.ReturnAdapter`/`apply_returns`는 원래 요청에 일반 최종 반환을 발행/보고 처리한다. 영상 다운로드 하위 단계에서 이것을 사용하면 MP4 완료처럼 독자 반환이 발생한다.

PR #3 `video_cloud.Ledger._mapping`은 order_root를 중앙 호스트에서 resolve하고, download acknowledge는 `Path(order_root)/destination`의 resolve/file_identity/stat을 수행한다. 기존 완료 action/asset 재사용 때도 local_path를 다시 stat한다. Mac에서 Windows 경로를 직접 열 수 있다는 전제가 들어 있다. 다운로드 기기도 `select_downloader`가 독자적으로 Mac 선호하므로 PR #4의 배정과 중복 판단한다.

실제 no-commit merge는 ide_bridge.py/prepare_source.py/SOURCE_MANIFEST.json에서 충돌했다. slack_dev.py는 텍스트상 자동 병합되지만 정책 안전성을 보장하지 않는다. 중앙 접수는 PR #4가 소유하고 PR #3 advance_host를 동시에 실행하지 않는다. 기존 stop_pending·수신 시각 기록과 일반 업무 반환은 유지한다. Cloud는 다운로드 기기를 다시 고르지 않고 PR #4의 이미 발급된 작업권 한 개만 소비한다.

## 연결 계약과 순서

1. 기존 인증/승인된 Store 접수·ACK·실제 sender·원 Slack parent 또는 Pixel receipt·운영자 주문 매핑을 읽는다. 원문 경로나 제목으로 scope/권한/기기를 추측하지 않는다. 같은 영상 최신 revision을 먼저 원장에 반영한다.
2. PR #4 전체 큐/필수 기능·계정·파일·고객 scope·신선도·화면·슬롯/명시 기기 가드를 사용해 다운로드 작업권을 한 번만 발급한다. 내부 하위 작업의 `result_policy=internal_video_download_v1`은 신뢰한 호스트가 설정하고 사용자 입력으로 받지 않는다. 필수 조건 실패/명시 기기 미지원은 대기하며 다른 기기로 몰래 돌리지 않는다.
3. 다운로드 하위 결과는 `video_download_receipt/v1` 구조만 허용한다. work ID·dispatch operation·source commit·device·원본 ID/부모·client/video/order scope를 기존 작업권과 대조한다. 결과에는 `owner_private` 입력 객체 provider/owner/object/version/bytes/SHA만 포함한다. Windows local_path/UNC/드라이브 경로는 입력으로 허용하지 않는다.
4. 완료 receipt는 내부용으로만 저장한다. PR #4 generic deliver/ReturnAdapter/자동 continue·reported 전환은 이 정책에서 막는다. 일반 원고/개발의 기존 네 문자열 반환은 그대로 동작한다.
5. PR #3은 명시적 `private_input_object` mapping 분기에서만 이 receipt를 받는다. 승인된 비공개 매체 verifier가 동일 원본/scope/객체/해시를 실제 조회했다는 경계가 필요하며, 없으면 차단한다. fixture에서는 가짜 비공개 객체 catalog를 조회한다. shape 검증/사용자 문자열/가짜 evidence만으로 실제 provider 인증을 주장하지 않는다. 기존 로컬 파일 경로 방식은 별도 분기로 유지한다.
6. PR #3 Pipeline이 같은 video/revision/operation으로 publish input→원격 작업→회수→필수 검수→원 요청 반환을 한 번씩 담당한다. 지연 receipt는 같은 operation lookup으로만 채택한다. 작업권/전송 응답 유실은 새 다운로드·새 Cloud task·새 반환의 권한이 아니다. 출력 회수는 중앙 호스트가 소유한 별도 fixture 파일에만 한다.
7. 최신 후속/중지는 이전 Cloud 결과를 막는다. 완료된 동일 원본은 검증된 private 객체로 재사용하되 과거 편집 결과를 새 revision 결과로 반환하지 않는다. 정상 원격 turn 종료 확인과 같은 task 후속 정책을 보존한다.

## 검증/롤백

가짜 어댑터로 Slack/Pixel 내부 접수, 원장 재시작, 중복 지시, ACK/다운로드·Cloud·회수·반환 응답 유실/지연, 잘못된 revision/해시/소유자/기기, Windows 경로 거부, 미지원/명시 기기, 이전 결과 차단, 일반 원고 반환 간섭을 검사한다. 실제 Pixel UI/HTTP·provider API·두 기기 화면/E2E는 범위 밖이다.

이 통합은 자동 운영 경로를 켜지 않는 fixture 후보이다. 운영 적용 전 현재 provider head와 다시 비교하고 실제 승인 어댑터·identity·공통 소스·객체 읽기/쓰기 범위·다운로드/화면 lease·원 반환처를 각각 검증해야 한다. rollback은 새 접수/배정 중지와 미확인 원장 보존이다. DB 삭제/lease 만료/예전 consumer 재활성화로 재실행하지 않는다.

## 고정 소스에서 확인한 코드 위치

| 정확한 소스 | 지점 | 병합에 필요한 처리 |
|---|---|---|
| PR #4 `device_dispatch.py:26,244,445` | result_value/finish/WorkerJournal이 네 문자열만 저장 | 신뢰한 영상 하위 작업에만 typed receipt 보존 |
| PR #4 `device_dispatch.py:352`, `device_route.py:199,264` | generic deliver/ReturnAdapter/apply_returns | 영상 내부 단계의 독자 반환·reported/continue 전환 차단 |
| PR #3 `video_cloud.py:229,239,261` | _mapping/acknowledge가 중앙에서 resolve/stat | 검증된 private_input_object 전용 분기, local_path 수용 금지 |
| PR #3 `video_cloud.py:169,191` | 기존 action/asset 재사용 시 local_path 재확인 | private object verifier로 동일 원본·scope·객체·해시 재조회 |
| PR #3 `video_cloud_pipeline.py:210` | 독자 select_downloader(Mac 우선) | integration은 이미 배정된 기기 하나만 제공 |

원본 확인 링크: [PR #4 결과 축약](https://github.com/hongdegree-spec/03reels/blob/6e0cff8eb6c4db33b7b6f051f9844728d5dca607/auto-dev-agent/device_dispatch.py#L26), [PR #4 일반 반환](https://github.com/hongdegree-spec/03reels/blob/6e0cff8eb6c4db33b7b6f051f9844728d5dca607/auto-dev-agent/device_route.py#L199), [PR #3 경로 확인](https://github.com/hongdegree-spec/03reels/blob/893fbc7720b6f253615fd7f9d468c7166d0ea1ca/auto-dev-agent/video_cloud.py#L239).

## 검증 결과와 남은 범위

신규 composition26개, PR #3 원장/파이프라인/접수/공정성/worker83개, PR #4 기존 관련167개를 합쳐276개를 로드했다. 앞선 main baseline에서 별도로 재현한 기존3개(공유 영상 지침2개·예약 조회 기대값1개)를 제외한273개가 통과했다. 별도 preflight/정책/소스28개도 통과했다. 새 가드 때문에 기존 PR #3 host 단위 검사는 명시적 legacy_advance로 호출했으며, 새 production advance가 두 host를 시작하지 않는 검사는 신규 composition에서 별도로 통과했다.

성공 fixture의 fake 장부는 다운로드 start1·input publish1·Cloud submit1·MP4 모양의 비미디어 bytes 회수1·원 요청 반환1이다. 재시작/중복 입력/늦은 ACK·receipt/유실 submit·회수·반환 뒤에도 이 수는 늘지 않았다. 최신 후속은 같은 task의 followup으로만 처리했고 낡은 revision·접수 중 후속/중지·기기/소유자/커밋/해시 불일치·Windows 경로·private verifier 부재는 이전 결과/Cloud 제출을 차단했다. 일반 원고 반환은 기존 ReturnAdapter/Store reported 경로로 독립적으로 통과했다.

모든 provider/기기/Slack·Pixel 반환은 가짜 객체이다. 실제 Pixel UI/HTTP 인증·실기기 다운로드·공유 저장소 접근·실제 provider submit/lookup·렌더/검수·미디어 반환은 이번 후보에서 실행하지 않았다. 수동 SPM 왕복 성공을 자동 provider 계약이나 두 기기 E2E 성공으로 확대하지 않는다.

현재 후보는 명시적인 FixtureHandoff만 연결한다. 실제 tick/advance에는 integration fixture-only 가드가 있으며 live 포트는 이 harness에서 거부한다. 운영 host bootstrap/실제 장치 증명·화면 lease/공통 소스·비공개 입력 객체의 실제 조회·준비 패키지/ASR·제작 검수·원래 UI 반환을 아직 연결하지 않았다. 현재 운영 DB의 기존 로컬-path download action을 새 private mapping으로 자동 변환하지 않는다. 별도 검증된 인계/원장 대조 전에는 기존 미확인 실행을 유지한다.

다음 provider head와 병합할 때는 이 두 고정 SHA 이후 변경을 다시 비교해야 한다. 특히 provider가 사용하는 객체 identity/version/hash/owner 계약과 lookup/늦은 결과·최신 revision·반환 영수증의 의미를 대조해야 하며 단순 cherry-pick/일괄 폴더 복사로 운영에 적용하면 안 된다. 이번에는 기존 PR #3/#4와 운영을 편집하지 않고 별도 PR 게시/푸시도 하지 않는다.

소스 무결성: 허용 목록/인증값 검사·257파일 export·별도 사본 strict 검증, 관련 Python69개 AST와 diff 검사도 통과했다. 이 검증은 live provider 인증이나 운영 가능 증명이 아니다.

재시작 직후 중지가 들어오는 경우에도 integration의 accept→binding 저장 사이 crash gap에서 기존 작업권을 읽어 정상 stop 대상으로 삼는다. 새 다운로드를 접수해서 소유권을 복구하지 않는다. fixture의 publish_inputs는 프로토콜 검사용 private 객체를 반환할 뿐 실제 준비 ZIP/원본 ASR·조립·렌더 입력 포맷을 검증하지 않았다. 실제 provider에서는 원본 객체와 파생 입력 패키지의 manifest/hash 관계도 별도로 대조해야 한다.
