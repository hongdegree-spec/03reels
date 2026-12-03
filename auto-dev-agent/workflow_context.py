"""Fresh repository workflow instructions for every Slack execution, without I/O to services."""
from hashlib import sha256
from episode_project import INSTRUCTIONS as EPISODE_PROJECT_INSTRUCTIONS


PROFILES = {
    'writing': {
        'channel': '원고작성',
        'terms': ('원고', '대본', '후킹', '릴스그룹', '레퍼런스', '리퍼런스', '음성추출', '음성 추출',
                  'content-pipeline/', 'reel-writer/', 'script-extractor/'),
        'inline': ('content-pipeline/AGENTS.md', 'reel-writer/AGENTS.md', 'reel-writer/WORKFLOW.md',
                   'script-extractor/AGENTS.md', 'script-extractor/EXTRACTION_GUIDE.md'),
        'required': ('content-pipeline/DEVELOPMENT_PLAN.md', 'content-pipeline/TEST_REPORT.md',
                     'reel-writer/WRITING_GUIDE.md', 'reel-writer/VOICE_GUIDE.md',
                     'reel-writer/MATERIAL_GUIDE.md', 'reel-writer/STRUCTURE_GUIDE.md',
                     'reel-writer/HOOK_GUIDE.md', 'reel-writer/SENTENCE_GUIDE.md'),
    },
    'video': {
        'channel': '영상편집',
        'terms': ('영상편집', '영상 편집', '촬영본', '자막', 'mp4', '영상편집기능/'),
        'inline': ('auto-dev-agent/EPISODE_PROJECTS.md', '영상편집기능/AGENTS.md', '영상편집기능/SLACK_COMMANDS.md', '영상편집기능/EDIT_GUIDE.md'),
        'required': ('영상편집기능/DEVELOPMENT_PLAN.md',),
    },
}


def read_required(root, relative):
    try:
        body = (root / relative).read_text(encoding='utf-8')
    except (OSError, UnicodeError) as exc:
        raise ValueError('필수 실행 지침을 읽을 수 없습니다: ' + relative) from exc
    if not body.strip():
        raise ValueError('필수 실행 지침이 비어 있습니다: ' + relative)
    return body


def build(root, channel, instruction):
    """Keywords select guidance only; they never dispatch work or grant authorization."""
    root = root.resolve()
    text = instruction.casefold()
    inline = ['AGENTS.md', 'auto-dev-agent/WORKFLOW_ROUTING.md', 'auto-dev-agent/WORK_BROWSER.md']
    required = []
    for profile in PROFILES.values():
        if channel == profile['channel'] or any(term.casefold() in text for term in profile['terms']):
            inline.extend(profile['inline'])
            required.extend(profile['required'])
    # No cache: resumed sessions and continuations must receive current policies.
    contents = {path: read_required(root, path) for path in dict.fromkeys(inline + required)}
    blocks = ['\n03reels 기능 실행 기준. 프로젝트 절대 루트: ' + str(root),
              '다음은 호스트가 현재 저장소에서 읽은 지침입니다. 과거 실행 경로 설명은 최신 사용자 결정이 우선합니다. '
              '문서 연결은 실행 권한을 추가하지 않습니다. 요청된 작업에 해당하는 기능만 사용하세요.']
    if channel == PROFILES['video']['channel'] or any(term.casefold() in text for term in PROFILES['video']['terms']):
        blocks.append(EPISODE_PROJECT_INSTRUCTIONS)
    for path in dict.fromkeys(inline):
        body = contents[path]
        blocks.append('\n--- ' + str(root / path) + ' · sha256=' + sha256(body.encode()).hexdigest() + ' ---\n' + body)
    if required:
        blocks.append('\n작업 전 해당 단계의 최신 내용·현재 개발/시험 상태를 추가로 읽을 필수 문서:\n' +
                      '\n'.join(str(root / path) for path in dict.fromkeys(required)))
    return '\n'.join(blocks) + '\n'
