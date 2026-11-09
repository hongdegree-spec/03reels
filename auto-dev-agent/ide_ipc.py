"""Version-pinned adapter to the installed VS Code Codex owner/follower IPC.

This uses the IDE's existing process, never starts/resumes a separate CLI.
The IPC is an installed-extension interface, not a public compatibility promise.
"""
import json
import os
import socket
import stat
import struct
import time
import uuid
from pathlib import Path

VERSIONS = {'initialize': 0, 'thread-owner-discovery': 1, 'thread-follower-start-turn': 2,
            'thread-follower-interrupt-turn': 4}


class IdeIPC:
    def __init__(self, path, timeout=8):
        path = Path(path)
        info = path.lstat()
        parent = path.parent.stat()
        if (not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid()
                or parent.st_uid != os.getuid() or parent.st_mode & 0o022):
            raise ValueError('현재 사용자 소유의 비공개 Codex IPC만 연결합니다.')
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.settimeout(timeout)
        try:
            self.socket.connect(str(path))
            self.client_id = 'initializing-client'
            self.client_id = self.call('initialize', {'clientType': 'vscode'})['result']['clientId']
        except BaseException:
            self.close()
            raise

    def close(self): self.socket.close()

    def send(self, value):
        raw = json.dumps(value, ensure_ascii=False).encode()
        self.socket.sendall(struct.pack('<I', len(raw)) + raw)

    def receive(self):
        def exact(size):
            chunks = bytearray()
            while len(chunks) < size:
                chunk = self.socket.recv(size - len(chunks))
                if not chunk: raise ConnectionError('VS Code IPC 연결 종료')
                chunks.extend(chunk)
            return bytes(chunks)
        size = struct.unpack('<I', exact(4))[0]
        if size > 64 * 1024 * 1024: raise ValueError('IDE IPC 프레임 상한 초과')
        return json.loads(exact(size))

    def call(self, method, params, target=None, request_id=None):
        if method not in VERSIONS: raise ValueError('허용되지 않은 IDE IPC 명령')
        request_id = request_id or str(uuid.uuid4())
        message = {'type': 'request', 'requestId': request_id, 'sourceClientId': self.client_id,
                   'version': VERSIONS[method], 'method': method, 'params': params, 'timeoutMs': 7000}
        if target: message['targetClientId'] = target
        self.send(message)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            result = self.receive()
            if result.get('type') == 'client-discovery-request':
                self.send({'type': 'client-discovery-response', 'requestId': result['requestId'],
                           'response': {'canHandle': False}})
            if result.get('type') == 'response' and result.get('requestId') == request_id:
                if result.get('resultType') != 'success':
                    raise RuntimeError(result.get('error', 'IDE IPC 요청 실패'))
                return result
            # Ignore unrelated client broadcasts, including historical snapshots.
        raise TimeoutError('VS Code IPC 응답 시간 초과')

    def owner(self, thread):
        try:
            return self.call('thread-owner-discovery', {'hostId': 'local', 'conversationId': thread})['handledByClientId']
        except RuntimeError as exc:
            if str(exc) == 'no-client-found': return None
            raise

    def start(self, thread, text, client_message_id, owner):
        params = {'conversationId': thread, 'turnStart': {
            'request': {'threadId': thread, 'input': [{'type': 'text', 'text': text}],
                        'clientUserMessageId': client_message_id},
            'context': {'inheritThreadSettings': True}}}
        result = self.call('thread-follower-start-turn', params, target=owner)
        turn = result['result']['result']['turn']
        if not turn.get('id'): raise ValueError('IDE 실행 ID가 없습니다.')
        return turn['id']

    def interrupt(self, thread, turn, owner):
        return self.call('thread-follower-interrupt-turn',
                         {'conversationId': thread, 'expectedTurnId': turn}, target=owner)
