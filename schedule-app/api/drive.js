'use strict';

/**
 * GET /api/drive
 * - 화면에 보이는([웹앱등록]) 대표님의 릴스를 구글 드라이브 폴더·파일과 짝지어 내려준다. 모두 끝난 대표님은 조회하지 않는다.
 * - 읽기 전용이고, 노션 상태를 바꾸지 않는다. 완료 처리는 사람이 화면에서 누를 때만 한다.
 * - 연결 키가 없으면 { ok:true, configured:false } 를 돌려준다.
 */

const N = require('./_notion');
const D = require('./_drive');

function bare(id) { return String(id || '').replace(/-/g, '').toLowerCase(); }

/* 노션 행 → 대표님별 릴스. 끝난 릴스는 폴더 링크만 쓴다 */
function reelsByClient(state) {
  const clients = {};
  state.clients.forEach(function (c) { clients[bare(c.id)] = c; });
  const byId = {};
  state.tasks.forEach(function (t) { byId[bare(t.id)] = t; });
  const reels = {};
  function reel(key, base) { return reels[key] || (reels[key] = Object.assign({ key: key, ids: [], done: false, topic: '', no: 0 }, base)); }
  state.tasks.forEach(function (t) {
    const app = /^cycle:(.+):(\d{4}-\d{2}):(\d+):[^:]+$/.exec(t.gen_key || '');
    const parent = byId[bare(t.parent_id)];
    let r = null;
    if (parent) {
      const no = /^릴스\s*_?\s*(\d+)/.exec(parent.title);
      r = reel(bare(parent.id), { no: no ? Number(no[1]) : 0, was: parent.was_no, test: !!no && !Number(no[1]), topic: parent.topic || '', folderId: D.folderIdOf(parent.folder_url), client: parent.client_id || t.client_id, name: parent.client_name, done: parent.status === '완료' });
    } else if (app && t.step !== 'etc') {
      r = reel(bare(t.client_id) + app[2] + ':' + app[3], { no: Number(app[3]), client: t.client_id, name: app[1] });
    }
    if (!r || t.step === 'etc') return;
    r.ids.push(bare(t.id));
    if (t.step === 'upload' && t.status === '완료') r.done = true;
  });
  const out = {};
  Object.keys(reels).forEach(function (k) {
    const r = reels[k];
    const c = clients[bare(r.client)];
    if (!r.ids.length || (c && String(c.check_status || '').replace(/\s/g, '') === '계약만료')) return;
    const name = D.bareName(c ? c.name : r.name);
    r.clientFolder = c ? c.folder_url : '';
    if (name) (out[name] = out[name] || []).push(r);
  });
  Object.keys(out).forEach(function (name) {
    if (out[name].every(function (r) { return r.done; })) delete out[name];
  });
  return out;
}

/* 화면의 드라이브 확인과 자동 확인(api/check.js)이 함께 쓴다. 읽기만 한다 */
async function scan(state, cfg) {
  const by = reelsByClient(state);
  const names = Object.keys(by);
  if (!names.length) return { reels: [], missing: [] };
  const token = await D.accessToken(cfg);
  const folders = await D.clientFolders(token);
  let reels = [];
  const missing = [];
  const trees = {};
  function treeOf(id) { return trees[id] || (trees[id] = D.readTree(token, id)); }
  await N.runWithConcurrency(names, 3, async function (name) {
    const found = await D.findForClient(token, folders, name, by[name], treeOf, by[name][0].clientFolder);
    if (found) reels = reels.concat(found);
    else missing.push(name);
  });
  return { reels: reels, missing: missing };
}

module.exports = async function handler(req, res) {
  if (req.method && req.method !== 'GET' && req.method !== 'HEAD') {
    return N.send(res, 405, { ok: false, error: 'GET 요청만 지원해요.' });
  }
  try {
    const cfg = D.driveConfig();
    if (!cfg) return N.send(res, 200, { ok: true, configured: false, reels: [] });
    return N.send(res, 200, Object.assign({ ok: true, configured: true }, await scan(await N.buildState(), cfg)));
  } catch (err) {
    const mapped = N.errorPayload(err);
    return N.send(res, mapped.status, mapped.payload);
  }
};
module.exports.scan = scan;
