'use strict';

/**
 * 바깥에서 바뀐 것을 노션에 반영하는 규칙. AI 없이 정해진 조건으로만 움직인다.
 * - 상태는 '검토 요청'까지만 바꾼다. '완료'는 항상 사람이 누른다.
 * - 이미 완료된 단계의 날짜는 바꾸지 않는다.
 * - 노션에서 직접 '진행 중'으로 바꾼 단계는 시작일을 기록한다. 그 전에 '대기'인 것을 본 단계만 적고, 언제 시작했는지 모르는 것은 비워 둔다.
 */

const N = require('./_notion');
const C = require('./_calendar');
const D = require('./_drive');

const P = N.P;

function p2(n) { return String(n).padStart(2, '0'); }

/* 노션 할 일 → 날짜 d, 시간 t(한국 시간) */
function stepOf(t) {
  const v = String(t.due || '');
  const base = { id: t.id, status: t.status };
  if (v.length <= 10) return Object.assign(base, { d: v, t: '' });
  const k = new Date(Date.parse(v) + 9 * 3600000).toISOString();
  return Object.assign(base, { d: k.slice(0, 10), t: k.slice(11, 16) });
}
async function saveDue(x, date, time) {
  const patch = {};
  patch[P.taskDue] = N.dateProp(time ? date + 'T' + time + ':00+09:00' : date);
  await N.updatePage(x.id, patch);
  x.d = date;
  x.t = time;
}

function bare(id) { return String(id || '').replace(/-/g, '').toLowerCase(); }
/* 노션 할 일 → 회차. 앱이 만든 회차는 생성 키로, 노션에 원래 있던 회차는 대표님과 계약 시작일로 묶는다 */
function roundsOf(state) {
  const names = {};
  state.clients.forEach(function (c) { names[bare(c.id)] = D.bareName(c.name); });
  const kids = {};
  state.tasks.forEach(function (t) { if (t.parent_id) (kids[bare(t.parent_id)] = kids[bare(t.parent_id)] || []).push(t); });
  const out = {};
  state.tasks.forEach(function (t) {
    const read = /^릴스\s*_?\s*(\d+)/.exec(t.title);
    const no = Number((read || [])[1] || 0);
    const cl = bare(t.client_id);
    if (t.parent_id || !read || !names[cl] || !t.round_start) return;
    const m = /^(round:[0-9a-f]{32}:\d{4}-\d{2}-\d{2}:)(\d+):parent$/.exec(t.gen_key || '');
    const prefix = m ? m[1] : 'round:' + cl + ':' + String(t.round_start).slice(0, 10) + ':';
    const g = out[prefix] = out[prefix] || { prefix: prefix, who: names[cl], reels: [], linked: false, made: false };
    const r = { id: t.id, slot: m ? m[2] : 'n' + p2(no) + (no ? '' : bare(t.id).slice(-4)), no: no, was: t.was_no, parent: stepOf(t), linked: t.calendar_linked, steps: {} };
    if (g.reels.some(function (x) { return x.slot === r.slot; })) r.slot += bare(t.id).slice(-4);
    (kids[bare(t.id)] || []).forEach(function (k) { if (!r.steps[k.step]) r.steps[k.step] = stepOf(k); });
    g.reels.push(r);
    if (m) g.made = true;
    if (t.calendar_linked) g.linked = true;
  });
  return Object.keys(out).map(function (k) {
    out[k].reels.sort(function (a, b) { return a.slot < b.slot ? -1 : 1; });
    return out[k];
  });
}

/* 캘린더의 촬영 일정을 찾는 기간(오늘부터의 날수): 최근 8주 ~ 앞으로 60일 */
const SHOOT_FROM = -56;
const SHOOT_TO = 60;
function dayKst(n) { return new Date(Date.now() + 9 * 3600000 + n * 86400000).toISOString().slice(0, 10); }
/* 일정 제목에 이름이 적힌 대표님. 이름이 겹치면 더 긴 이름을 고른다 */
function clientOf(clients, title) {
  const text = String(title).replace(/\s/g, '');
  return clients.filter(function (c) { const n = D.bareName(c.name); return n && text.indexOf(n) >= 0; })
    .sort(function (a, b) { return D.bareName(b.name).length - D.bareName(a.name).length; })[0] || null;
}

/* 중지한 회차의 릴스를 뺀 상태. 중지한 동안에는 파일과 일정이 바뀌어도 노션을 고치지 않는다 */
function withoutStopped(state) {
  const off = {};
  state.tasks.forEach(function (t) { if (/^stop:/.test(t.gen_key || '') && t.status !== '완료') off[t.gen_key.slice(5)] = true; });
  if (!Object.keys(off).length) return state;
  const first = {};
  state.clients.forEach(function (c) { first[bare(c.id)] = String(c.contract_start || '').slice(0, 10); });
  const gone = {};
  state.tasks.forEach(function (t) {
    const cl = bare(t.client_id);
    const app = /^cycle:.+:(\d{4}-\d{2}):\d+:[^:]+$/.exec(t.gen_key || '');
    const start = app ? first[cl] || app[1] + '-01' : String(t.round_start || '').slice(0, 10);
    if (start && !t.parent_id && off[cl + ':' + start]) gone[bare(t.id)] = true;
  });
  return Object.assign({}, state, { tasks: state.tasks.filter(function (t) { return !gone[bare(t.id)] && !gone[bare(t.parent_id)]; }) });
}

/* 사람이 캘린더에서 옮긴 앱 일정의 날짜를 노션에 넣는다. reels의 날짜도 함께 고친다. 바꾼 릴스 단계 수를 돌려준다 */
async function pullRound(token, prefix, who, reels) {
  let n = 0;
  for (const m of await C.pullMoves(token, prefix, C.planOf(prefix, who, reels))) {
    for (const r of m.item.reels) {
      const x = r.steps[m.item.step];
      if (x.status === '완료') continue;
      await saveDue(x, m.date, m.time);
      if (m.item.step === 'upload' && r.parent && r.parent.status !== '완료') await saveDue(r.parent, m.date, '');
      n += 1;
    }
  }
  return n;
}

/**
 * 새 편집본이 올라온 편집 단계를 '검토 요청'으로 바꾼다. 바꿨으면 true
 * - 진행 중: 처음 보는 편집본이면 바꾼다. 사람이 되돌렸으면 같은 파일로 다시 바꾸지 않는다.
 * - 수정 중: 피드백할 때 있던 파일과 다른 새 파일이 올라왔을 때만 바꾼다. 그 기록이 없으면 지금 파일을 기준으로 적어만 둔다.
 */
async function editArrived(id, sigs) {
  const page = await N.getPage(id);
  if (!page || page.archived || page.in_trash || !N.hasMarker(page, P.taskRule)) return false;
  const rule = N.plainRichText(page.properties[P.taskRule]);
  const seen = N.seenEdit(rule);
  const status = N.mapTaskPage(page).status;
  const fresh = sigs.some(function (s) { return !seen || seen.indexOf(s) < 0; });
  if (!fresh || ['진행 중', '검토 요청', '수정 중'].indexOf(status) < 0) return false;
  const go = status === '진행 중' || (status === '수정 중' && !!seen);
  const patch = {};
  const next = N.withSeenEdit(rule, sigs);
  patch[P.taskRule] = N.richText(go ? N.withLog(next, '검토 요청', N.todayKst()) : next);
  if (go) patch[P.taskStatus] = N.selectProp('검토 요청');
  await N.updatePage(id, patch);
  return go;
}

/* 시작일 기록을 볼 단계 행. 상위 릴스와 정산 같은 기록 행은 뺀다. 시작 기록이 이미 있으면 다시 적지 않는다 */
function stepRows(state, status, seen) {
  const top = {};
  state.tasks.forEach(function (t) { if (t.parent_id) top[bare(t.parent_id)] = true; });
  return state.tasks.filter(function (t) {
    return N.STEPS.some(function (s) { return s.key === t.step; }) && !top[bare(t.id)] && t.status === status && t.wait_seen === seen && !started(t);
  });
}
function started(t) { return t.history.some(function (h) { return h.k === 's'; }); }
/* 줄마다 노션을 다시 읽어 그대로일 때만 '일정 규칙'의 기록을 고친다. 한 줄이 실패해도 나머지는 이어서 한다. 고친 수를 돌려준다 */
async function noteRows(rows, status, seen, until, write) {
  let n = 0, bad = null;
  await N.runWithConcurrency(rows, 3, async function (t) {
    if (Date.now() > until) return;
    try {
      const page = await N.getPage(t.id);
      if (!page || page.archived || page.in_trash || !N.hasMarker(page, P.taskRule)) return;
      const now = N.mapTaskPage(page);
      const rule = N.plainRichText(page.properties[P.taskRule]);
      if (now.status !== status || now.wait_seen !== seen || started(now) || /중지전=/.test(rule)) return;
      const next = write(rule, page);
      if (next.length > 1900) return;  // 원래 글이 잘리지 않게 한다
      const patch = {};
      patch[P.taskRule] = N.richText(next);
      await N.updatePage(t.id, patch);
      n += 1;
    } catch (e) { bad = bad || e; }
  });
  if (bad) throw Object.assign(new Error(bad.message), { changed: n });
  return n;
}
/**
 * 노션에서 직접 '진행 중'으로 바꾼 단계의 시작일을 적는다(2027-01-01 사용자 결정).
 * 날짜는 그 줄을 마지막으로 고친 날이다. 확인이 늦어도 바꾼 날에 가깝게 남는다
 */
function noteStarts(state) {
  return noteRows(stepRows(state, '진행 중', true), '진행 중', true, Infinity, function (rule, page) {
    const at = Date.parse(page.last_edited_time || '');
    const today = N.todayKst();
    const day = at ? new Date(at + 9 * 3600000).toISOString().slice(0, 10) : today;
    return N.withLog(rule, '진행 중', day < today ? day : today);
  });
}
/* 아직 시작 전인 단계를 '대기'로 봤다고 적어 둔다. 한 번만 적는다. until이 지나면 남은 것은 다음 확인 때 한다 */
function noteWaits(state, until) {
  return noteRows(stepRows(state, '대기', false), '대기', false, until, function (rule) { return N.withWait(rule, N.todayKst()); });
}

module.exports = { noteStarts: noteStarts, noteWaits: noteWaits, SHOOT_FROM: SHOOT_FROM, SHOOT_TO: SHOOT_TO, dayKst: dayKst, clientOf: clientOf, saveDue: saveDue, withoutStopped: withoutStopped, stepOf: stepOf, roundsOf: roundsOf, pullRound: pullRound, editArrived: editArrived };
