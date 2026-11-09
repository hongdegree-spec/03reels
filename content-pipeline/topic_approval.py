"""Page-scoped topic gate. Receipts are written by the trusted human intake host."""
import hashlib
import json


def proposal(page, selection):
    value = {'page_id': page['id'], 'client': page['properties']['클라이언트'],
             'topic': selection['topic'], 'selection': selection}
    digest = hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return {'page_id': value['page_id'], 'client': value['client'],
            'topic': value['topic'], 'proposal_sha256': digest}


def approved(request, receipt):
    # A model selection, timeout, generic review state, or another page's
    # approval cannot authorize writing. Preserve the explicit user message.
    return (isinstance(receipt, dict) and receipt.get('source') == 'user'
            and receipt.get('decision') == 'approved'
            and isinstance(receipt.get('message'), str) and bool(receipt['message'].strip())
            and all(receipt.get(k) == v for k, v in request.items()))
