"""Mount in the EXISTING authenticated Pixel host; no new server or public port.

The host must register pixel_read/pixel verifiers using its existing session,
origin and CSRF checks. Request body identities/commands do not grant authority.
"""
from dot_task_hub import disconnected_snapshot
import re


class PixelDot:
    def __init__(self,hub=None):self.hub=hub
    def snapshot(self,request_credential=None):
        if self.hub is None:return disconnected_snapshot()
        self.hub._proof('pixel_read',{},request_credential)
        return self.hub.snapshot()
    def submit(self,body,request_credential=None):
        if self.hub is None:raise ValueError('DOT_CANONICAL_QUEUE_NOT_CONNECTED')
        return dict(request_id=body.get('request_id'),**self.hub.pixel(body,request_credential))
    def receipt(self,request_id,request_credential=None):
        if not isinstance(request_id,str) or not re.fullmatch('[a-f0-9]{32}',request_id):raise ValueError('EXACT_PIXEL_RECEIPT_REQUIRED')
        if self.hub is None:return dict(found=False,request_id=request_id,queue_connected=False)
        self.hub._proof('pixel_read',{'request_id':request_id},request_credential)
        row=self.hub.db.execute('SELECT task,revision FROM dot_events WHERE id=?',('pixel:'+request_id,)).fetchone()
        return dict(found=bool(row),request_id=request_id,**({'task_id':row['task'],'revision':row['revision']} if row else {}))
