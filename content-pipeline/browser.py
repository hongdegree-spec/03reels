"""Read authenticated Chrome tabs with explicit tab and host selection; no credential reads."""
import json
import subprocess
from urllib.parse import urlparse


class ChromeTab:
    preferred_tabs = {}

    @classmethod
    def configure(cls, tabs):
        if set(tabs) - {'instagram.com', 'datalab.naver.com'} or any(type(v) is not int or v <= 0 for v in tabs.values()):
            raise ValueError('자동화 브라우저 탭 설정 오류')
        cls.preferred_tabs = dict(tabs)

    def __init__(self, host):
        if host not in ('instagram.com', 'datalab.naver.com'):
            raise ValueError('Unsupported browser host')
        self.host = host
        self.tab_id = self.preferred_tabs.get(host)

    def execute(self, code):
        # Select by exact saved tab ID after first discovery. Never silently switch tabs.
        host_condition = f'(URL of t starts with "https://{self.host}/" or URL of t starts with "https://www.{self.host}/")'
        condition = f'(id of t as text) is "{int(self.tab_id)}" and {host_condition}' if self.tab_id else host_condition
        script = '''tell application "Google Chrome"
set matches to {}
repeat with w in windows
set n to 0
repeat with t in tabs of w
set n to n + 1
if %s then
set end of matches to {w, t, n}
end if
end repeat
end repeat
if count of matches is not 1 then error "Expected one target tab"
set chosen to item 1 of matches
set w to item 1 of chosen
set t to item 2 of chosen
set active tab index of w to item 3 of chosen
set index of w to 1
activate
set resultValue to execute t javascript %s
return (id of t as text) & linefeed & resultValue
end tell''' % (condition, json.dumps(code, ensure_ascii=False))
        try:
            result = subprocess.run(['osascript', '-e', script], capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            raise RuntimeError('Chrome 제어 응답 시간 초과. macOS 자동화 허용과 브라우저 상태를 확인한 뒤 재개하세요.') from None
        if result.returncode:
            raise RuntimeError(result.stderr.strip()[:500])
        tid, value = result.stdout.split('\n', 1)
        self.tab_id = int(tid)
        return value.strip()

    def read(self, code):
        value = json.loads(self.execute('JSON.stringify({url:location.href,data:(' + code + ')})'))
        if (urlparse(value['url']).hostname or '').removeprefix('www.') != self.host:
            raise RuntimeError('Target tab navigated to another host')
        return value
