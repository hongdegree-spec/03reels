'use strict';

/**
 * POST /api/check — 드라이브·캘린더·노션에서 바뀐 것을 노션에 반영한다
 * GET  /api/check — 노션·드라이브·캘린더 연결 상태만 확인한다. 아무것도 바꾸지 않고 비밀값은 돌려주지 않는다
 * 화면을 열 때와 구글 자동 실행(10분마다)이 부른다. 몇 번을 불러도 결과가 같다.
 * - 드라이브: 새 편집본이 올라온 편집 단계 → 검토 요청
 * - 캘린더  : 앱이 넣은 일정을 사람이 옮김 → 노션 날짜 변경
 * - 노션    : 직접 '진행 중'으로 바꾼 단계 → 시작일 기록. 구글 연결이 없어도 한다
 * - 캘린더  : 직접 적은 촬영 일정 → 바꾸지 않고 asks로 돌려줘 화면에서 묻는다
 */

const N = require('./_notion');
const D = require('./_drive');
const C = require('./_calendar');
const Y = require('./_sync');
const drive = require('./drive');

function bare(id) { return String(id || '').replace(/-/g, '').toLowerCase(); }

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

/* 캘린더와 이어진 회차. 업로드까지 끝난 회차는 보지 않는다 */
function linkedRounds(state) {
  return Y.roundsOf(state).filter(function (g) {
    return g.linked && g.reels.some(function (r) { return !r.steps.upload || r.steps.upload.status !== '완료'; });
  });
}
async function checkRounds(state, token) {
  let changed = 0;
  const errors = [];
  await N.runWithConcurrency(linkedRounds(state), 2, async function (g) {
    const n = await Y.pullRound(token, g.prefix, g.who, g.reels);
    if (!n) return;
    changed += n;
    // 옮긴 날짜로 제목과 표식을 다시 맞춘다
    errors.push.apply(errors, (await C.syncEvents(token, g.prefix, C.planOf(g.prefix, g.who, g.reels))).errors);
  });
  if (errors.length) throw Object.assign(new Error(errors[0]), { changed: changed });
  return changed;
}

/* 직접 적은 촬영 일정 중 어느 릴스인지 물어볼 것. 최근 8주 ~ 앞으로 60일
   하루에 여러 편을 찍으므로, 그날 촬영인 릴스가 이미 있어도 그때 시작한 회차에 촬영일이 빈 릴스가 남아 있으면 그 릴스만 계속 묻는다(more)
   4주가 넘은 일정은 이미 끝난 릴스의 촬영일 때가 많다. 그때 이미 시작한 회차의 안 끝난 릴스가 있고,
   촬영일을 적지 않은 채 끝난 릴스가 없을 때만 묻는다 */
async function askShoots(state, token) {
  const events = await C.ownShoots(token, Y.dayKst(Y.SHOOT_FROM), Y.dayKst(Y.SHOOT_TO));
  const recent = Y.dayKst(-28);
  const clients = state.clients.filter(function (c) { return c.check_status.replace(/\s/g, '') !== '계약만료'; });
  const byId = {};
  state.tasks.forEach(function (t) { byId[bare(t.id)] = t; });
  function startOf(t) { return String((byId[bare(t.parent_id)] || t).round_start || '').slice(0, 10); }
  const asks = [];
  events.forEach(function (e) {
    const client = Y.clientOf(clients, e.title);
    if (!client) return;
    const mine = state.tasks.filter(function (t) { return bare(t.client_id) === bare(client.id) || (byParent(state, t) === bare(client.id)); });
    if (mine.some(function (t) { return t.gen_key === 'event:' + bare(client.id) + ':' + e.id; })) return;
    const shoots = mine.filter(function (t) { return t.step === 'shoot'; });
    const more = !!e.key || shoots.some(function (t) { return Y.stepOf(t).d === e.date; });
    let open = shoots.filter(function (t) { return t.status !== '완료'; });
    if (more) open = open.filter(function (t) { return !t.due && startOf(t) && startOf(t) <= e.date; });
    if (e.date < recent) {
      if (shoots.some(function (t) { return t.status === '완료' && !t.due; })) return;
      open = open.filter(function (t) { return startOf(t) && startOf(t) <= e.date; });
    }
    if (open.length) asks.push({ id: e.id, title: e.title, date: e.date, time: e.time, client_id: client.id, more: more, tasks: open.map(function (t) { return t.id; }) });
  });
  return asks;
}
/* 하위 단계 행은 대표님 연결이 비어 있을 수 있어 상위 릴스를 따른다 */
function byParent(state, t) {
  if (!t.parent_id) return '';
  const p = state.tasks.filter(function (x) { return bare(x.id) === bare(t.parent_id); })[0];
  return p ? bare(p.client_id) : '';
}

/* 연결 항목을 하나씩 확인해 무엇을 고쳐야 하는지 알려 준다 */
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
  for (const step of Object.keys(C.NAMES)) {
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
    const errors = [];
    const changed = { edit: 0, date: 0, start: 0 };
    let asks = [], cfg = null;
    if (!N.notionConfig().token) return N.send(res, 200, { ok: true, configured: false, changed: changed, asks: asks, errors: errors });
    const until = Date.now() + 30000;
    // 한쪽 연결이 안 돼도 다른 쪽은 계속 확인한다
    async function safe(job) { try { await job(); } catch (e) { errors.push(e.message); return e; } }
    await safe(async function () { cfg = D.driveConfig(); });
    const state = Y.withoutStopped(await N.buildState());
    // 편집본 확인과 같은 칸을 고치므로 먼저 끝낸다
    const s = await safe(async function () { changed.start = await Y.noteStarts(state); });
    if (s && s.changed) changed.start = s.changed;
    if (cfg) await Promise.all([
      safe(async function () { changed.edit = await checkDrive(state, cfg); }),
      safe(async function () {
        if (!C.REEL_STEPS.some(C.calendarId)) return;
        const token = await D.accessToken(cfg, C.SCOPE);
        const e = await safe(async function () { changed.date = await checkRounds(state, token); });
        if (e && e.changed) changed.date = e.changed;
        asks = await askShoots(state, token);
      }),
    ]);
    await safe(async function () { await Y.noteWaits(state, until); });
    return N.send(res, 200, { ok: true, configured: !!cfg, changed: changed, asks: asks, errors: errors });
  } catch (err) {
    const mapped = N.errorPayload(err);
    return N.send(res, mapped.status, mapped.payload);
  }
};
