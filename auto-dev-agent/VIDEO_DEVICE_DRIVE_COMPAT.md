# 완료된 integration 후보와 PR #3 Drive 보호 후속의 격리 호환 검사

## 고정 기준

- 앞선 완료 integration: `432572a58dbd2ab6f8b8e7e5f15863965eaf8f19` (로컬 전용).
- 그 두 부모: PR #4 `6e0cff8eb6c4db33b7b6f051f9844728d5dca607`, PR #3 `893fbc7720b6f253615fd7f9d468c7166d0ea1ca`.
- 이번에 추가 비교한 PR #3 exact SHA: `7db29fc46bd78fdd897ae1ae0022dbe4477e24bc`.
- 별도 공간 `03reels-video-device-drive-compat`, 브랜치 `codex/video-device-drive-compat-fixture-20261122`에서만 비교/보완했다. 앞선 완료 후보와 기존 두 PR/운영을 편집하지 않았으며 푸시/PR 게시도 하지 않는다. 진행 중인 다른 provider 변경을 기다리거나 가져오지 않는다.

상위 작업에서 Mac과 실제 Windows lch WSL2가 같은 PR #4 `6e0cff8`에서 각40개 사전검사를 통과했다고 확인했다. 이 증거는 이 호환 작업에서 PC를 조작하거나 재실행한 결과가 아니다. 두 기기 간 실제 작업권/다운로드/Cloud/반환 성공도 아니며 새 integration/compat 소스를 두 기기에 설치한 증거도 아니다. 수동 SPM 실촬영 Cloud→소유자 비공개 Drive MP4 왕복과 준비 단계의 모의 검증도 계속 구분한다. 고객 파일은 열지 않았다.

## 새 #3 diff와 실제 호환 지점

`893fbc7..7db29fc`는 SOURCE_MANIFEST.json, CLOUD_VIDEO.md, video_cloud_pipeline.py, 신규 video_drive_output.py/test_video_drive_output.py의5파일이다. 원장·접수·기기 배정·렌더 코어는 이 후속에서 바뀌지 않았다.

1. Pipeline의 google_drive 출력은 등록된 media.validate_output을 요구한다. environment/task/revision/input SHA/output SHA·bytes binding을 만들고 회수 전과 최종 반환 직전 현재 권한/버전/객체/바이트 metadata를 다시 확인한다. 캐시된 회수 영수증도 권한 검사 면제가 아니다.
2. PrivateDriveOutputs는 신뢰한 기존 connection/owner/정확한 My Drive root/environment, 실제 task verifier와 전체 소유자 전용 ACL·file ID/version/SHA/bytes를 요구한다. upload/download 의도를 먼저 저장하고 응답 유실은 같은 operation lookup만 허용한다. 실제 콜백/bridge가 자동으로 연결되는 것은 아니다.
3. DriveMediaAdapter는 기존 입력 어댑터를 감싸 새 출력 보호를 제공한다. 하지만 **기존 입력 verify_private_input을 전달하지 않았다.** 앞선 typed private-input integration과 그대로 조합하면 FixtureHandoff 생성에서 `Approved private input verifier required`가 발생했다. 한 테스트로 수정 전 재현했고, 이 별도 후보에서만 좁은 forwarding 메서드를 추가했다. 입력 callback 자체가 없으면 `PRIVATE_INPUT_VERIFIER_REQUIRED`로 Cloud submit 전에 차단한다. 출력 인증이 입력 인증을 대신하지 않는다.
4. Drive 출력 reference는 connection_id/root_id/binding 등 추가 필드를 가진다. 출력 전용 경계에서 처리하며 PR #4 다운로드 입력의 엄격한 schema를 느슨하게 풀지 않았다. 풍부한 Drive 출력 object를 다운로드 입력 receipt로 재해석하지 않는다.
5. 새 receive_output payload에는 binding이 추가되어 effect operation hash도 달라진다. 이전 회수 파일을 새 의도로 자동 채택/덮어쓰기/재다운로드하지 않는다. fixture의 이전 파일 충돌은 TARGET_EXISTS, 이후 조회는 NOT_STARTED로 보존됐다. 운영의 이전 미확인 effect/Drive journal은 별도 영수증 대조가 필요하며 이 후보는 자동 DB migration/repair를 제공하지 않는다.

## 추가 검증 — 모두 비고객 fixture

수정 전: 새 DriveMediaAdapter와 기존 FixtureHandoff 조합1건이 입력 verifier 미전달 오류로 실패함을 확인했다.

수정 후: **56개 통과** — 새 조합8개 + 새 PR #3 Drive 보호22개 + 앞선 integration26개. 추가 검사 범위:

- PR #4 다운로드 작업권1회 → typed 내부 receipt → 기존 private input catalog 검증 → PR #3 google_drive 출력 보호 → 회수 → 원 요청 반환. host 재시작/중복 뒤에도 fake 다운로드 start1·Cloud submit1·출력 upload1·최종 반환1.
- 독립 바이트 검증용 읽기1회와 host 회수1회를 구분했다. 두 번의 읽기를 중복 업로드/Cloud 실행 성공으로 표현하지 않는다.
- 검수 대기 후 캐시된 root/객체가 shared가 되면 반환 차단. 회수 뒤 반환 직전 권한이 철회돼도 반환0이며, 원 상태 확인 뒤 같은 task/파일/operation만 이어간다.
- 등록 output validator 부재, task/revision/input SHA binding 변경, 입력 verifier 부재는 회수/반환/Cloud submit의 해당 경계에서 차단.
- 이전 host 회수 파일과 새 Drive read intent 불일치는 새 전송 없이 보존. upload 응답 유실과 마지막 반환 응답 유실은 lookup으로만 복구.
- 풍부한 Drive 출력 reference와 엄격한 typed 다운로드 입력을 별도 검증. 일반 원고 반환·Windows 경로 거부·최신 후속/중지 등의 앞선26개도 그대로 통과.

기존273개 전체를 이유 없이 다시 실행하지 않았다. 새 Pipeline 분기/Drive 모듈/입력 전달에 영향을 받는56개를 추가 검증했고 별도 preflight/정책/소스28개도 통과했다. 앞선 main baseline의 기존3개 실패는 해결/통과로 바꾸지 않았다.

## 아직 준비 단계인 범위

실제 Google Drive/Cloud/Slack/Pixel API, 새 upload/download, 렌더/FFmpeg, 실제 두 기기 실행·화면 lease·UI 접수는 수행하지 않았다. 테스트의 provider/task verifier는 명시적 fixture이며 live 인증·ACL 조회 증거가 아니다. 출력 클래스의 엄격한 root/ACL 필수 필드가 실제 기존 연결에서 제공되는지와 지원 host bootstrap, 실제 private input 검증, 준비 패키지/원본 ASR 관계, 원래 Slack/Pixel UI 반환은 여전히 별도 검증 대상이다.

이 결과로 migration/rollout을 켜지 않는다. 기존 #3/#4의 exact snapshot 다음 변경이 또 생기면 영향 diff를 따로 비교해야 한다. 새 포트·SSH·VPN·권한·서비스·비용을 만들지 않았다. 고객/꽃나음·기존 Slack/paused 작업과 운영 파일은 건드리지 않았다.

후속 후보 소스 무결성: 261파일 allowlist/인증값 검사·export·별도 사본 strict 검증, 관련 Python72개 AST·diff 검사 통과. 소스 무결성은 live 서비스나 실제 두 기기 연동 증명이 아니다.
