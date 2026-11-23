"""Internal video download result contract; no paths, I/O, authority or transport."""
import re

POLICY = 'internal_video_download_v1'
SCHEMA = 'video_download_receipt/v1'
SCOPE = ('client_id','video_id','order_id')


def require(value, message):
    if not value:
        raise ValueError(message)


def private_input(value):
    from video_cloud import Ledger
    require(isinstance(value,dict) and value.get('kind')=='private_media', 'Private input object required')
    Ledger._library(value)
    require(value['access']=='owner_private', 'Owner-private input required')
    require(set(value)=={'kind','access','provider_id','owner_id','object_id','version','bytes','sha256','name'}, 'Unexpected private input fields')
    require(not any(x in value['object_id'] for x in ('\\',':','/')), 'Object ID cannot be a Windows/local path')
    return value


def mapping(value):
    require(isinstance(value,dict) and set(value)=={
        'boundary','file_id','parent_id','client_id','video_id','order_id','device_id','role','evidence'},
        'Only explicit private-object source mapping is supported')
    require(value['boundary']=='private_input_object' and value['role']=='original', 'Original private input mapping required')
    require(all(isinstance(value[k],str) and value[k] for k in value), 'Mapping identifiers required')
    require(value['device_id'] in ('mac','pc'), 'Known assigned download device required')
    return value


def receipt(value, job):
    require(isinstance(value,dict) and set(value)=={
        'schema','work_id','dispatch_operation','source_revision','device','file_id','parent_id',
        'scope','input','completed','evidence'}, 'Internal structured download receipt required')
    require(value['schema']==SCHEMA and value['completed'] is True and bool(value['evidence']), 'Completed download proof required')
    for field, expected in (('work_id',job['id']),('dispatch_operation',job['dispatch_operation']),
                            ('source_revision',job['source_revision']),('device',job['assigned_device'])):
        require(value[field]==expected, 'Download work/device/source receipt mismatch')
    expected = job['download_source']
    require(value['file_id']==expected['file_id'] and value['parent_id']==expected['parent_id']
            and value['scope']=={k:expected[k] for k in SCOPE}, 'Original source/scope receipt mismatch')
    obj=private_input(value['input'])
    require(obj['provider_id']==job['input_provider_id'] and obj['owner_id']==job['input_owner_id'], 'Approved private input boundary mismatch')
    return value


def result(value, job):
    require(job.get('feature')=='video_download' and job.get('stage')=='download'
            and value.get('state')=='done', 'Internal policy only supports completed video download')
    return {**{k:value[k] for k in ('state','summary','verification','question')},
            'download_receipt':receipt(value.get('download_receipt'),job)}
