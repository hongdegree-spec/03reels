'use strict';

/**
 * POST /api/check — 드라이브와 캘린더에서 바뀐 것을 노션에 반영한다
 * GET  /api/check — 노션·드라이브·캘린더 연결 상태만 확인한다. 아무것도 바꾸지 않고 비밀값은 돌려주지 않는다
 * 화면을 열 때와 구글 자동 실행(10분마다)이 부른다. 몇 번을 불러도 결과가 같다.
 * - 드라이브: 새 편집본이 올라온 편집 단계 → 검토 요청
 * - 캘린더  : 앱이 넣은 일정을 사람이 옮김 → 노션 날짜 변경
 * - 캘린더  : 직접 적은 촬영 일정 → 바꾸지 않고 asks로 돌려줘 화면에서 묻는다
 */

const N = require('./_notion');
const D = require('./_drive');
const C = require('./_calendar');
const Y = require('./_sync');
const drive = require('./drive');

function bare(id) { return String(id || '').replace(/-/g, '').toLowerCase(); }
function dayKst(n) { return new Date(Date.now() + 9 * 3600000 + n * 86400000).toISOString().slice(0, 10); }

async function checkDrive(state, cfg) {
  const byId = {};
  state.tasks.forEach(function (t) { byId[bare(t.id)] = t; });
  let changed = 0;
  // 번호와 주제가 모두 맞는 확실한 편집본만 반영한다. 애매한 파일은 화면에서 묻는다
  const hits = (await drive.scan(state, cfg)).reels.map(function (r) {
    return { ids: r.ids, sigs: [r.edit, r['final']].reduce(function (all, x) { return x && x.sure ? all.concat(x.files.map(function (f) { return f.sig; })) : all; }, []) };
  }).filter(function (r) { return r.sigs.length; });
  await N.runWithConcurrency(hits, 3, async function (r) {
    const t = r.ids.map(function (id) { return byId[id]; }).filter(function (x) { return x && x.step === 'edit' && x.status !== '완료' && x.status !== '대기'; })[0];
    if (t && await Y.editArrived(t.id, r.sigs)) changed += 1;
  });
  return changed;
}

/* 앱이 등록한 회차. 업로드까지 끝난 회차는 보지 않는다 */
function appRounds(state) {
  const names = {};
  state.clients.forEach(function (c) { names[bare(c.id)] = D.bareName(c.name); });
  const out = {};
  state.tasks.forEach(function (t) {
    const m = /^(round:([0-9a-f]{32}):\d{4}-\d{2}-\d{2}:)(\d+):(\w+)$/.exec(t.gen_key || '');
    if (!m || !names[m[2]]) return;
    const g = out[m[1]] = out[m[1]] || { prefix: m[1], who: names[m[2]], reels: {}, linked: false };
    const r = g.reels[m[3]] = g.reels[m[3]] || { slot: m[3], no: 0, parent: null, steps: {} };
    if (m[4] !== 'parent') { r.steps[m[4]] = Y.stepOf(t); return; }
    r.parent = Y.stepOf(t);
    r.no = Number((/^릴스\s*_?\s*(\d+)/.exec(t.title) || [])[1] || 0);
    if (t.calendar_linked) g.linked = true;
  });
  return Object.keys(out).map(function (k) {
    out[k].reels = Object.keys(out[k].reels).sort().map(function (s) { return out[k].reels[s]; });
    return out[k];
  }).filter(function (g) {
    return g.linked && g.reels.some(function (r) { return !r.steps.upload || r.steps.upload.status !== '완료'; });
  });
}
async function checkRounds(state, token) {
  let changed = 0;
  const errors = [];
  await N.runWithConcurrency(appRounds(state), 2, async function (g) {
    const n = await Y.pullRound(token, g.prefix, g.who, g.reels);
    if (!n) return;
    changed += n;
    // 옮긴 날짜로 제목과 표식을 다시 맞춘다
    errors.push.apply(errors, (await C.syncEvents(token, g.prefix, C.planOf(g.prefix, g.who, g.reels))).errors);
  });
  if (errors.length) throw Object.assign(new Error(errors[0]), { changed: changed });
  return changed;
}

/* 직접 적은 촬영 일정 중 아직 어느 릴스인지 모르는 것. 최근 4주 ~ 앞으로 60일 */
async function askShoots(state, token) {
  const events = await C.ownShoots(token, dayKst(-28), dayKst(60));
  const asks = [];
  events.forEach(function (e) {
    const title = e.title.replace(/\s/g, '');
    const client = state.clients.filter(function (c) { const n = D.bareName(c.name); return n && title.indexOf(n) >= 0; })
      .sort(function (a, b) { return D.bareName(b.name).length - D.bareName(a.name).length; })[0];
    if (!client) return;
    const mine = state.tasks.filter(function (t) { return bare(t.client_id) === bare(client.id) || (byParent(state, t) === bare(client.id)); });
    if (mine.some(function (t) { return t.gen_key === 'event:' + bare(client.id) + ':' + e.id; })) return;
    const shoots = mine.filter(function (t) { return t.step === 'shoot'; });
    // 그날 촬영으로 적힌 릴스가 이미 있으면 이어진 일정으로 본다
    if (shoots.some(function (t) { return Y.stepOf(t).d === e.date; })) return;
    const open = shoots.filter(function (t) { return t.status !== '완료'; });
    if (open.length) asks.push({ id: e.id, title: e.title, date: e.date, time: e.time, client_id: client.id, tasks: open.map(function (t) { return t.id; }) });
  });
  return asks;
}
/* 하위 단계 행은 대표님 연결이 비어 있을 수 있어 상위 릴스를 따른다 */
function byParent(state, t) {
  if (!t.parent_id) return '';
  const p = state.tasks.filter(function (x) { return bare(x.id) === bare(t.parent_id); })[0];
  return p ? bare(p.client_id) : '';
}

/* 연결 6가지를 하나씩 확인해 무엇을 고쳐야 하는지 알려 준다 */
async function connections() {
  const items = [];
  async function test(name, job) {
    const row = { name: name, ok: false, note: '' };
    items.push(row);
    try { row.note = await job() || ''; row.ok = !row.note; } catch (e) { row.note = N.errorPayload(e).payload.error || e.message; }
    return row.ok;
  }
  let cfg = null;
  await test('노션', async function () { if (!N.notionConfig().token) return N.NOT_CONFIGURED_MSG; await N.buildState(); });
  const key = await test('구글 연결 키', async function () {
    cfg = D.driveConfig();
    if (!cfg) return '환경변수 GOOGLE_SERVICE_ACCOUNT_JSON이 비어 있어요.';
    await D.accessToken(cfg);
  });
  const wait = '구글 연결 키를 먼저 넣어 주세요.';
  await test('드라이브 01클라이언트', async function () {
    if (!key) return wait;
    return await D.canAddFolder(await D.accessToken(cfg, D.WRITE_SCOPE)) ? '' : '폴더를 ‘편집자’로 공유해 주세요.';
  });
  for (const step of ['script', 'shoot', 'upload']) {
    await test('캘린더 ' + C.NAMES[step], async function () { return key ? C.problem(await D.accessToken(cfg, C.SCOPE), step) : wait; });
  }
  return { ok: true, ready: items.every(function (x) { return x.ok; }), items: items };
}

module.exports = async function handler(req, res) {
  const method = (req.method || 'GET').toUpperCase();
  if (method === 'GET') return N.send(res, 200, await connections());
  if (method !== 'POST') {
    res.setHeader('Allow', 'GET, POST');
    return N.send(res, 405, { ok: false, error: '지원하지 않는 요청이에요.' });
  }
  try {
    const cfg = D.driveConfig();
    if (!cfg || !N.notionConfig().token) return N.send(res, 200, { ok: true, configured: false, changed: { edit: 0, date: 0 }, asks: [], errors: [] });
    const state = await N.buildState();
    const errors = [];
    const changed = { edit: 0, date: 0 };
    let asks = [];
    // 한쪽 연결이 안 돼도 다른 쪽은 계속 확인한다
    async function safe(job) { try { await job(); } catch (e) { errors.push(e.message); return e; } }
    await Promise.all([
      safe(async function () { changed.edit = await checkDrive(state, cfg); }),
      safe(async function () {
        if (!Object.keys(C.NAMES).some(C.calendarId)) return;
        const token = await D.accessToken(cfg, C.SCOPE);
        const e = await safe(async function () { changed.date = await checkRounds(state, token); });
        if (e && e.changed) changed.date = e.changed;
        asks = await askShoots(state, token);
      }),
    ]);
    return N.send(res, 200, { ok: true, configured: true, changed: changed, asks: asks, errors: errors });
  } catch (err) {
    const mapped = N.errorPayload(err);
    return N.send(res, mapped.status, mapped.payload);
  }
};
