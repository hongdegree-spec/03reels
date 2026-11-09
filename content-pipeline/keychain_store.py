"""Store the approved Notion credential in macOS Keychain without argv/files."""
import ctypes as C
import getpass
import re

SERVICE = 'com.cindy.03reels.content-pipeline.notion'
SLACK_SERVICE = 'com.cindy.03reels.content-pipeline.slack'


def store_notion_token(value):
    if not isinstance(value, str) or not re.fullmatch(r'(?:ntn_|secret_)[A-Za-z0-9_-]{20,}', value):
        raise ValueError('Notion API 토큰 형식을 확인하지 못했습니다.')
    return _store(SERVICE, value)


def store_slack_token(value):
    if not isinstance(value, str) or not re.fullmatch(r'xoxb-[A-Za-z0-9-]{20,}', value):
        raise ValueError('Slack 봇 토큰 형식을 확인하지 못했습니다.')
    return _store(SLACK_SERVICE, value)


def _store(service, value):
    if service not in (SERVICE, SLACK_SERVICE):
        raise ValueError('허용되지 않은 키체인 서비스입니다.')
    sec = C.CDLL('/System/Library/Frameworks/Security.framework/Security')
    cf = C.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    pointer, uint = C.c_void_p, C.c_uint32
    class Attribute(C.Structure):
        _fields_ = [('tag', uint), ('length', uint), ('data', pointer)]
    class Attributes(C.Structure):
        _fields_ = [('count', uint), ('attr', C.POINTER(Attribute))]
    def native(lib, name, args, result=C.c_int32):
        fn = getattr(lib, name); fn.argtypes = args; fn.restype = result
        return fn
    release = native(cf, 'CFRelease', [pointer], None)
    trusted_app = native(sec, 'SecTrustedApplicationCreateFromPath', [C.c_char_p, C.POINTER(pointer)])
    make_string = native(cf, 'CFStringCreateWithCString', [pointer, C.c_char_p, uint], pointer)
    make_array = native(cf, 'CFArrayCreate', [pointer, C.POINTER(pointer), C.c_long, pointer], pointer)
    make_access = native(sec, 'SecAccessCreate', [pointer, pointer, C.POINTER(pointer)])
    create = native(sec, 'SecKeychainItemCreateFromContent', [uint, C.POINTER(Attributes), uint, pointer, pointer, pointer, C.POINTER(pointer)])
    refs = []
    def check(status, operation):
        if status:
            raise RuntimeError('키체인 ' + operation + ' 실패 (OSStatus ' + str(status) + ')')
    try:
        app = pointer(); check(trusted_app(b'/usr/bin/security', C.byref(app)), '접근 실행 파일 설정'); refs.append(app)
        apps = make_array(None, (pointer * 1)(app), 1, None); refs.append(apps)
        label = make_string(None, service.encode(), 0x08000100); refs.append(label)
        access = pointer(); check(make_access(label, apps, C.byref(access)), '접근 권한 생성'); refs.append(access)
        # Only this exact service/account is created; an existing item is preserved.
        values = [(0x73766365, service.encode()), (0x61636374, getpass.getuser().encode()), (0x6c61626c, service.encode())]
        buffers = [C.create_string_buffer(v) for _, v in values]
        attrs = (Attribute * len(values))(*[Attribute(tag, len(v), C.cast(buf, pointer)) for (tag, v), buf in zip(values, buffers)])
        attr_list = Attributes(len(values), attrs)
        secret = C.create_string_buffer(value.encode())
        item = pointer()
        status = create(0x67656e70, C.byref(attr_list), len(value.encode()), secret, None, access, C.byref(item))
        C.memset(C.addressof(secret), 0, C.sizeof(secret))
        if status == -25299:
            raise RuntimeError('같은 키체인 항목이 이미 있습니다. 기존 연결을 확인하고 보존합니다.')
        check(status, '저장'); refs.append(item)
        return {'stored': True, 'service': service, 'account': getpass.getuser()}
    finally:
        for ref in reversed(refs):
            if ref: release(ref)
