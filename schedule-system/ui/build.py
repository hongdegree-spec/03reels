#!/usr/bin/env python3
"""앱 화면 원본(schedule-app/public)으로 최종 화면 확인용 HTML 한 파일을 만든다.

사용: python3 schedule-system/ui/build.py
결과: schedule-system/ui/index.html과, 웹 링크로 여는 똑같은 파일 docs/index.html
(가짜 데이터만 쓰고 서버와 노션에 연결하지 않는다)
"""
import pathlib
import re

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent
APP = ROOT / 'schedule-app' / 'public'
# GitHub Pages는 저장소 맨 위의 docs 폴더만 웹에 연다. 그래서 다른 문서는 웹 주소로 열리지 않는다
OUTS = [HERE / 'index.html', ROOT / 'docs' / 'index.html']
TITLE = '스케줄 앱 최종 화면 확인용'


def swap(text, old, new):
    """원본이 바뀌어 고칠 자리를 못 찾으면 틀린 파일을 만들지 않고 멈춘다"""
    assert text.count(old) == 1, '원본에서 고칠 자리를 찾지 못했어요: ' + old
    return text.replace(old, new)


def swap_re(pattern, new, text):
    text, n = re.subn(pattern, lambda _: new, text, count=1, flags=re.S)
    assert n == 1, '원본에서 고칠 자리를 찾지 못했어요: ' + pattern
    return text


page = (APP / 'index.html').read_text(encoding='utf-8')
demo = (APP / 'demo.js').read_text(encoding='utf-8')

# 주소에 ?demo=1 이 없어도 늘 가짜 데이터로, 구글을 연결한 뒤의 화면으로 연다
demo = swap_re(r"\n  if \(!/\[\?&\]demo=1[^\n]*return;", '', demo)
demo = swap_re(r'var google = [^;]*;', 'var google = true;', demo)
# 내 컴퓨터에서 파일로 열어도 가짜 서버의 주소를 똑같이 알아본다(윈도우는 파일 주소에 드라이브 이름이 끼어든다)
demo = swap(demo, 'new URL(url, location.href)', "new URL(url, 'https://ui.invalid')")
# 이 파일에는 돌아갈 실제 화면이 없다
demo = swap(demo, '    bar.appendChild(out);\n', '')
demo = demo.replace('</script', '<\\/script')

page = swap(page, '<script src="demo.js"></script>', '<script>\n' + demo + '\n</script>')
page = swap_re(r'<title>.*?</title>', '<title>' + TITLE + '</title><meta name="robots" content="noindex">', page)
page = swap(page, '<!doctype html>', '<!doctype html>\n<!-- schedule-system/ui/build.py로 만든 파일. 직접 고치지 말고 schedule-app/public을 고친 뒤 다시 만든다 -->')

for out in OUTS:
    out.parent.mkdir(exist_ok=True)
    out.write_text(page, encoding='utf-8')
    print(out.relative_to(ROOT), len(page.encode('utf-8')), 'bytes')
