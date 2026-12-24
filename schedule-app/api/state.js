'use strict';

/**
 * GET /api/state
 * - [웹앱등록] 마커가 있는 클라이언트 DB·업무DB 행만 노션에서 조회해 내려준다.
 * - NOTION_TOKEN 미설정 시 { ok:true, configured:false, clients:[], tasks:[] } 반환.
 */

const N = require('./_notion');

module.exports = async function handler(req, res) {
  if (req.method && req.method !== 'GET' && req.method !== 'HEAD') {
    return N.send(res, 405, { ok: false, error: 'GET 요청만 지원해요.' });
  }
  try {
    const state = await N.buildState();
    return N.send(res, 200, state);
  } catch (err) {
    const mapped = N.errorPayload(err);
    return N.send(res, mapped.status, mapped.payload);
  }
};
