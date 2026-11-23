# 공식 파일·Cloud 어댑터 구체화 — 격리 후보

기준 커밋 `d9d6d8896339e85279acb5429386ed0052692e14`를 보존하여 별도
`codex/official-media-adapter-prep-20261122`에서 준비했다. 운영·PR #3/#4·기존 고객 요청은
수정하지 않았다. PR #3 provider 작업의 새 커밋을 기다리거나 변경하지 않았으며, 이 후보는
그 작업이 제공할 기존 provider 계약을 재사용한다. 새 포트·서버·SSH/VPN·OAuth·API 키·과금은 없다.

## 실행 가능한 코드와 경계

### PC 완료 → 권한이 확인된 비공개 입력

`official_media_adapters.PCCompletionIssuer`는 PC/WSL 로컬에서만 생성된다. 기존
WorkerJournal에 **동일 operation·정규화 job·진행/완료 상태**가 있어야 한다. 실제 clean
checkout SHA, 배정 PC, download 단계, 내부 반환 정책, 승인된 원본 MP4 MIME/파일ID/부모ID/
크기/SHA가 모두 맞아야 영수증을 발행한다. 파일은 승인 다운로드 루트의 일반 파일이어야 한다.
원본 SHA는 최초 한 번 계산하고 이후에는 inode/크기/mtime/ctime으로 변경을 차단한다.
임의 Slack 본문의 파일 경로·계정·SHA·기기 주장은 이 생성기의 입력으로 사용하지 않는다.

`OwnerPrivateInputTransfer`는 동일 operation에 한 번만 provider.upload를 호출한다.
업로드 intent를 먼저 커밋하고, 소유한 파일 descriptor를 `O_NOFOLLOW`로 열어 고정 사본을 만든다.
기존 PR #3 `PrivateDriveOutputs`와 같은 provider 메서드
`identity/metadata/upload/download/find_exact`를 사용한다. 기존 owner-only ACL 검증 함수도
그대로 재사용한다. 새 인증이나 전송 서비스를 구현하지 않았다.

승인된 정확한 connection/owner/root, 60초 이내 인증 관찰, owner 단독 권한, 비공개 My Drive
폴더를 확인한 뒤 전송한다. 생성 객체의 부모·이름·버전·크기·SHA와 ACL을 읽고, 독립 다운로드의
SHA까지 일치해야 확인된다. 단절·오류 뒤에는 이름/정확한 root로 조회만 한다. 미확인 생성이나
미완성 읽기를 다시 실행하지 않는다. 소스/독립 사본의 전체 해시를 매 poll마다 다시 읽지 않는다.

`internal_download_result`는 기존 `video_download_receipt/v1`과 4개 요약 필드로 변환한다.
다운로드가 최종 Slack 답변을 발행하지 않는다. WorkerJournal과 중앙 Ledger의 기존
identity/token 검사를 통과한 결과만 중앙에 들어갈 수 있다.

`CentralPrivateInputVerifier`는 중앙 Ledger에 확인된 동일 내부 영수증이 있는지 확인한 뒤
현재 객체 권한·버전·SHA를 조회한다. PC issuer나 로컬 파일 경로가 없으며 Mac에서 Windows
경로를 resolve/stat하는 fallback이 없다. 전달 JSON만 보유했다고 PC 진본으로 인정하지 않는다.

**현재 미연결:** 승인된 PC↔중앙 transport와 PC/Mac/Cloud에서 사용할 동일 권한의 실제 Drive
provider binding. Drive 커넥터의 upload_file은 도구 런타임에 존재하는 절대 파일 경로를 요구한다.
PC의 Windows 경로를 Mac 도구에 넣는 것으로 이 경계를 해결할 수 없다. 기존 인증을 worker로
복사하거나 비밀값을 추출하지 않았다. provider가 없으면 생성자에서 차단되며 빈 성공 stub은 없다.

### 확인된 Cloud 환경으로 한 번만 제출

`official_cloud_cli.OfficialCloudCLI`는 실제 subprocess를 사용하는 실행 코드다. 단, 다음
조건을 갖춘 신뢰된 호스트 설정이 있어야 한다.

- 기존 CLI 절대 경로와 격리 workspace. 새 CLI 설치·별도 API 키를 사용하지 않는다.
- `namespace=official_cli`, 공식 CLI 환경 picker에서 관측된 실제 환경 ID와 승인 증거.
  Dot/app 환경 설정 ID나 기존 task 목록의 ID를 임의 대입하지 않는다.
- 해당 **단일 trial nonce**에 대한 실행 승인. 다른 nonce/scope로 두 번째 작업을 만들 수 없다.
- 시작 직전 기존 CLI login status와 범위가 고정된 Cloud list의 실제 인증 조회 성공.
- 미디어일 때는 승인된 비공개 입력을 그 Cloud 환경에서 같은 크기/SHA로 읽었다는 어댑터 증거,
  실제 원격 worker 소스 SHA·branch와 그 검증 증거. 이 조건을 bool만 추정하여 설정하지 않는다.

원자적 intent 뒤 공식 `cloud exec --env <확인된 CLI ID> --attempts 1`을 한 번 실행한다.
선택된 remote branch가 있으면 명시한다. 응답에서 알게 된 첫 task ID는 종료 코드가 실패여도
보존한다. 공식 list JSON의 `cursor`를 따라 정확한 ID/환경/실제 한국어 제목을 확인한다.
제목이 다르면 같은 task를 보존한 채 차단하며 새 task로 바꾸지 않는다. `exec` 응답 timeout,
알 수 없는 결과·재시작은 조회만 허용한다. 제출 영수증은 입력 전달/렌더/회수/반환 성공이 아니다.

**기존 task 후속:** 현재 관측한 CLI help는 exec/status/list/apply/diff다. 같은 task에 입력하는
공식 CLI 명령은 확인하지 못했다. `followup`은 같은 ID를 반환하고 typed blocked로 끝나며 새
exec를 호출하지 않는다. 아직 구현·검증되지 않은 기능을 성공 stub으로 반환하지 않는다.

**공식 지원 대안:** 앱 도구 `list_cloud_environments` → runnable environmentConfigId로
`create_thread(target=codexCloud)` → 반환된 정확한 app threadId/hostId를 `read_thread`와
`send_message_to_thread`에 사용하는 경로가 도구 선언에 있다. 이 ID는 CLI ID와 별개다.
현재 목록 호출은 응답 없이 대기하여 대기를 중단했고 결과는 미확인이다. runnable target이나
CLI task↔app thread 대응을 확인하지 못했다. OS worker에서 이 앱 도구를 호출할 공식 runtime
binding도 없다. 수동 UI 조작·수동 JSON 복사를 자동 후속 연결로 세지 않는다.

### 출력 식별 → 정확한 한 번의 스레드 파일 반환

`ReviewedTaskOutput`은 기존 Cloud Ledger의 최신 task/revision·검수 상태와 실제 출력,
Cloud FFmpeg·로컬 render0·HyperFrames0·한국어 자막 증거·원음 증거를 확인한다.
과거 SPM task/object/SHA 제외 목록이 필요하다. 기존 `PrivateDriveOutputs.validate_output`의
인증된 task binding과 현재 owner-only ACL·버전 검사를 재사용한다.

`ExactThreadFileReturn`은 기존 `영상편집기능/editor/slack_upload.py`의 실제 업로더를 호출한다.
허용된 workspace/채널/정확한 root/지시 ID·게시 승인을 고정한다. 회수된 파일 SHA와 바이트를
확인하고, 인증 workspace가 다르면 upload URL 요청 전에 차단한다. 기존 업로더의 고정 사본,
전송 SHA, files.getUploadURLExternal → bytes → files.completeUploadExternal과 영속 outbox를
재사용한다. 같은 지시에 다른 결과를 두 번째로 보내지 않는다. 완료 응답이 끊기면 기존
`DELIVERY_UNCERTAIN`으로 남기고 자동 업로드/공유를 반복하지 않는다. inner sent 영수증이 있는
크래시는 기존 file ID를 회수할 수 있다. 미확인 전송의 실제 Slack 조회/해소는 아직 별도 경계다.

각 새 저널은 전용 ownership marker를 요구한다. 운영 큐처럼 다른 스키마를 가진 기존 DB를
지정하면 쓰기 연결 전에 거부한다. 이 보호는 임의 장소에 운영 DB를 복사해도 쓸 수 있다는
허가가 아니다. 실제 실행은 계속 별도 승인된 격리 상태 디렉터리에서만 해야 한다.

## 실제 관찰·통과·차단

- 기존 Slack 업로더 `--auth-only` 실제 rc0:
  `permission_granted`, `files_write=true`, `upload_attempted=false`.
  이 인증 범위는 시험 채널/메시지/영상 공유 승인을 뜻하지 않는다.
- 앱 Cloud 환경 목록 호출: 응답 없음 → 대기 중단, **성공/빈 목록으로 판정하지 않음**.
  이미 승인·확인된 별도 target을 확보하지 못했으므로 중립 Cloud 생성도 하지 않았다.
- 부모가 전달한 Windows CLI 환경 이름 매핑 조회의 승인 정책 사전 차단을 재시도/우회하지 않았다.
- 실제 Mac에서 새 neutral-submit CLI를 승인 false 설정으로 실행한 결과 rc2:
  `EXACT_CLOUD_EXECUTION_RELEASE_REQUIRED`, `command_counts={}`. Cloud subprocess0/작업0이다.
- 이번 구현 검사42개는 neutral bytes·provider fixture·공식 CLI subprocess 응답 fixture·기존
  Slack HTTP mock으로 통과했다. 실제 미디어나 PC/Drive/Cloud/Slack 서비스 왕복 성공이 아니다.
- 기존 모의273개, 이전 Drive/준비70개, 업로더 HTTP12개는 유지된다. main 기존 실패3개는
  이전과 같이 명시 제외하며 해결한 것으로 세지 않는다.

새 검사는 실제 Ledger의 자동 PC 선택 → 한 번의 grant → 실제 WorkerJournal → 새 영수증/
private transfer → 중앙 객체 검증의 **로컬 fixture 조합**을 포함한다. 같은 작업권이 아닌 완료,
다른 버전/원본 해시·루트 밖 파일/심볼릭 링크, 동시 전송2개, 지연/단절/오류/재시작, stale auth,
ACL/버전/내용 변경, 해시 cache, Cloud 두 번째 scope/기존 ID·제목 오류·지원하지 않는 후속,
과거 출력·자막/원음 증거 누락, workspace 불일치·원 스레드 반환·중복/미확인 첨부를 검사했다.

SPM 원본 접근0, 실제 Drive 업로드0, Cloud 작업 생성0, 렌더0, Slack 파일/메시지 쓰기0.
현재 채널/수신기 설정·서비스·원래 세션과 고객/꽃나음/기존 Slack 요청은 그대로다.

## 실행 명령과 정확한 남은 설정

격리 checkout의 루트에서 Mac/WSL 모두 실행 가능한 비미디어 smoke:

```sh
(cd auto-dev-agent && python3 -m unittest test_official_media_adapters test_official_cloud_cli -q)
```

네트워크·인증·큐 arm이 없는 설정 감사:

```sh
python3 auto-dev-agent/official_adapter_preflight.py --config device-setup/official-adapters.example.json
```

이 명령은 현재 모든 단계 미완성/operational_ready=false를 출력한다. 설정이 채워져도
configuration_complete는 실제 검증 성공을 뜻하지 않으며 operational_ready를 true로 만들지 않는다.

중립 CLI 실행 예제 설정은 `device-setup/official-cloud-cli.example.json`이다. 승인·환경이 비어 있어
차단되는 것이 정상이다. **거절된 Windows 조회를 대신 실행하는 명령이 아니다.** 같은 기존
호스트의 실제 승인된 CLI 환경 확인·한 건의 별도 중립 실행 승인이 생기기 전 실행하지 않는다.

```sh
python3 auto-dev-agent/official_cloud_cli.py neutral-submit --database '<전용 격리 상태>/cloud.sqlite3' --binary '<기존 확인된 CLI 절대경로>' --workspace '<격리 checkout>' --config '<승인된 로컬 CLI 설정>' --trial-id '<승인한 동일 32자리 nonce>'
```

동일 DB·nonce로 `lookup`은 같은 task를 조회하고 `followup-status`는 지원되지 않는 후속의
차단 상태/기존 ID를 보여준다. 새 DB/nonce로 재시도하지 않는다. 이 CLI에는 미디어 제출·전송을
설정만으로 활성화하는 entry가 없다. 실제 미디어는 승인된 host adapter를 검증한 후 연결해야 한다.

최소 설정/검증 항목:

| 구간 | 필요한 정확한 값·증거 | 현재 |
|---|---|---|
| PC | 실제 승인 transport/기기 identity, 공통 clean SHA, 기존 WorkerJournal DB, 승인 다운로드 root, 원본 file/parent ID·MIME·bytes·SHA, 신선 runtime/슬롯 | 없음. 로컬 fixture만 검증 |
| 비공개 입력 | 기존 provider binding, connection/owner/root ID, owner-only ACL, PC 업로드·중앙 조회·Cloud 읽기 각 실행 주체의 기존 승인/인증 | 미설정 |
| Cloud 제출 | CLI namespace의 실제 승인 환경 ID/발견 증거, 실행기 인증, 단일 nonce 승인, 검증된 원격 branch/SHA, 입력 materialization | 미설정·Windows 조회 차단 유지 |
| Cloud 후속 | 별도 공식 app runtime 접근, 실제 app thread/host와 기존 CLI task의 검증된 대응·동일 task 메시지 승인 | 미검증·CLI 후속 미지원 |
| 결과 | 같은 task/revision/input/output SHA·자막/원음 증거, 비공개 output object/version/ACL, 이전3.3초 샘플 제외 ID/SHA | 실제 증거 없음 |
| Slack 파일 | 부모가 정한 시험 채널·root·공개 범위·한 번 공유 승인, 두 실제 수신기 제외, 해당 workspace files:write, 현재 검수 verifier | files:write 조회만 성공, 나머지 없음 |

PC→Mac 연결 수단이 현재 없으므로 새 listener·포트·SSH/VPN·remote shell을 켜지 않았다.
최소 필요한 것은 **기존 승인 연결**이 정확한 peer identity를 확인하고, 중앙 grant/operation/token과
소스 SHA를 PC에 전달하고, 같은 operation의 ACK/완료/조회만 중앙에 돌려주는 범위다.
포트가 필요하다면 운영과 분리된 단일 endpoint/인증·허용 peer/최소 메시지 범위/해제 방법의
구체 승인이 먼저 필요하다. 임의 inbound 포트·계정 권한·shell 명령 권한을 추가하지 않는다.
기존 outbound Drive 경로는 파일 경계를 해결할 수 있어도 PC 기기 증명·작업권 통신을 대신하지 않는다.

기존/신규 시험 채널이 아직 없으므로 실제 Slack 시험은 계속 닫혀 있다. 운영 수신기를 끄거나
채널 등록을 바꾸어 시험 조건을 만들지 않는다. 설정을 철회해도 intent/first task ID/영수증은
보존한다. 불명 실행의 자동 재시작·원본 재다운로드·새 Cloud 렌더·두 번째 파일 반환은 하지 않는다.

공식 근거: [Codex CLI](https://learn.chatgpt.com/docs/developer-commands?surface=cli),
[Drive files metadata](https://developers.google.com/workspace/drive/api/reference/rest/v3/files),
[Slack getUploadURLExternal](https://docs.slack.dev/reference/methods/files.getUploadURLExternal/),
[Slack completeUploadExternal](https://docs.slack.dev/reference/methods/files.completeUploadExternal/).

최종 로컬 검증: 회귀273 + 이전/신규112 + source/preflight28 + uploader12 = **425개 통과**.
위112개 중 이번 추가 검사는42개다. source-only export **277개 strict 검증**, Python **83개 AST**,
`git diff --check` 통과. 운영 파일4개 기존 해시와 `d9d6d88` 작업공간의 clean/head 보존을 확인했다.
