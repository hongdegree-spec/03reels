'use strict';

/**
 * 구글 캘린더 도우미 (외부 npm 의존성 없음)
 * - 연장 등록으로 만든 회차의 일정을 넣고, 날짜가 바뀌면 앱이 넣은 일정만 옮긴다.
 * - 앱이 넣은 일정을 사람이 캘린더에서 옮기면 그 날짜를 찾아 준다(pullMoves). 노션에 쓰는 일은 부르는 쪽이 한다.
 * - 직접 적은 촬영 일정은 릴스와 이어지면 표식(own)만 붙인다. 그 뒤로 날짜를 함께 옮기고 제목은 바꾸지 않는다.
 * - 어떤 일정도 지우지 않는다. 대표님을 삭제할 때만 예외로, 앱이 넣은 일정 중 오늘부터 남은 것을 지운다(removeLeft).
 * - 규칙: schedule-system/docs/05-sync-and-data-rules.md 5절
 */

const crypto = require('crypto');

const SCOPE = 'https://www.googleapis.com/auth/calendar.events';
const NAMES = { script: '원고', shoot: '약속', upload: '업로드', short: '단기플젝' };
const ENVS = { script: 'GOOGLE_CALENDAR_SCRIPT_ID', shoot: 'GOOGLE_CALENDAR_SHOOT_ID', upload: 'GOOGLE_CALENDAR_UPLOAD_ID', short: 'GOOGLE_CALENDAR_SHORT_ID' };
/* 릴스 3단계만 자동 일정을 만들고 옮긴다. short(단기플젝)는 연결 확인만 하고 릴스 일정과 섞지 않는다 */
const REEL_STEPS = ['script', 'shoot', 'upload'];

function calendarId(step) { return String(process.env[ENVS[step]] || '').trim(); }

async function call(token, id, path, body, method) {
  const resp = await fetch('https://www.googleapis.com/calendar/v3/calendars/' + encodeURIComponent(id) + '/events' + path, {
    method: method || (body ? 'POST' : 'GET'),
    headers: Object.assign({ Authorization: 'Bearer ' + token }, body ? { 'Content-Type': 'application/json' } : {}),
    body: body ? JSON.stringify(body) : undefined,
  });
  return { status: resp.status, ok: resp.ok, json: await resp.json().catch(function () { return {}; }) };
}
function fail(step, status) {
  return Object.assign(new Error(status === 403 || status === 404
    ? '‘' + NAMES[step] + '’ 캘린더에 일정을 넣을 권한이 없어요. 캘린더를 연결 계정에 ‘일정 변경’ 권한으로 공유해 주세요.'
    : '‘' + NAMES[step] + '’ 캘린더에 연결하지 못했어요 (HTTP ' + status + ').'), { status: 502 });
}

/* 연결 확인용: '' 정상, 아니면 고칠 것 */
async function problem(token, step) {
  if (!calendarId(step)) return '환경변수 ' + ENVS[step] + '가 비어 있어요.';
  const r = await call(token, calendarId(step), '?maxResults=1');
  if (!r.ok) return fail(step, r.status).message;
  return ['writer', 'owner'].indexOf(r.json.accessRole) >= 0 ? '' : fail(step, 403).message;
}

function whenOf(e) {
  const s = e.start || {};
  if (s.date || !s.dateTime) return { date: s.date || '', time: '' };
  const k = new Date(Date.parse(s.dateTime) + 9 * 3600000).toISOString();
  return { date: k.slice(0, 10), time: k.slice(11, 16) };
}
async function listEvents(token, step, query) {
  const out = [];
  let next = '';
  do {
    const r = await call(token, calendarId(step), '?' + new URLSearchParams(Object.assign({
      singleEvents: 'true', maxResults: '2500', timeZone: 'Asia/Seoul',
    }, query, next ? { pageToken: next } : {})).toString());
    if (!r.ok) throw fail(step, r.status);
    (r.json.items || []).forEach(function (e) {
      if (e.status === 'cancelled') return;
      out.push(Object.assign(whenOf(e), {
        id: e.id, title: String(e.summary || '').normalize('NFC'), key: ((e.extendedProperties || {}).private || {}).key || '',
        at: ((e.extendedProperties || {}).private || {}).at || '', round: ((e.extendedProperties || {}).private || {}).round || '',
        own: ((e.extendedProperties || {}).private || {}).own === '1',
      }));
    });
    next = r.json.nextPageToken || '';
  } while (next);
  return out;
}

function addDay(d) { return new Date(Date.parse(d + 'T00:00:00Z') + 86400000).toISOString().slice(0, 10); }
/* 시간이 있으면 그 시간부터 1시간, 없으면 종일. 종일↔시간으로 바꿀 때 남는 값은 null로 지운다 */
function period(date, time) {
  if (!time) return { start: { date: date, dateTime: null, timeZone: null }, end: { date: addDay(date), dateTime: null, timeZone: null } };
  const end = new Date(Date.parse(date + 'T' + time + ':00Z') + 3600000).toISOString().slice(0, 19);
  return { start: { date: null, dateTime: date + 'T' + time + ':00', timeZone: 'Asia/Seoul' }, end: { date: null, dateTime: end, timeZone: 'Asia/Seoul' } };
}

function atOf(x) { return x.date + '|' + x.time; }
/* 앱 일정에 붙이는 표식. at은 앱이 마지막으로 맞춘 날짜라서, 지금 날짜와 다르면 사람이 캘린더에서 옮긴 것이다 */
function marks(round, x, own) { return { private: Object.assign({ round: round, key: x.key, at: atOf(x) }, own ? { own: '1' } : {}) }; }
function todayKst() { return new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10); }
/* 같은 날 이미 있는 이 대표님 일정인지. 제목에 다른 릴스 번호가 적혀 있으면 아니다 */
function sameEvent(e, x, round) {
  const no = /릴스\s*(\d+)/.exec(e.title);
  return e.date === x.date && e.round !== round && e.title.indexOf(x.who) >= 0 && !/취소/.test(e.title) &&
    (x.step === 'shoot' ? /촬영/.test(e.title) : !e.key) && (!no || !!e.key || x.nos.indexOf(Number(no[1])) >= 0);
}
function p2(n) { return String(n).padStart(2, '0'); }

/**
 * 회차의 릴스 → 캘린더 일정 목록. 원고·촬영은 같은 날짜와 시간끼리 1건, 업로드는 편마다 1건
 * reels: [{ slot, no, steps: { script|shoot|upload: { d, t } } }]
 */
function planOf(prefix, who, reels) {
  const plan = [];
  REEL_STEPS.forEach(function (step) {
    const groups = {};
    reels.forEach(function (r) {
      const x = r.steps[step];
      if (!x || !x.d) return;
      const g = x.d + '|' + x.t + (step === 'upload' ? '|' + r.slot : '');
      (groups[g] = groups[g] || { step: step, date: x.d, time: x.t, who: who, key: prefix + r.slot + ':' + step, reels: [] }).reels.push(r);
    });
    Object.keys(groups).forEach(function (k) {
      const g = groups[k];
      // 테스트 릴스는 번호가 모두 00이라 한 번만 적는다
      const nos = g.reels.map(function (r) { return r.no; }).filter(function (n, i, list) { return list.indexOf(n) === i; }).sort(function (a, b) { return a - b; });
      // 직접 적은 일정에는 바꾸기 전 번호가 적혀 있을 수 있다
      g.nos = nos.concat(g.reels.map(function (r) { return r.was; }).filter(Boolean));
      g.done = g.reels.every(function (r) { return r.steps[step].status === '완료'; });
      const run = nos.length > 1 && nos[nos.length - 1] - nos[0] === nos.length - 1;
      g.title = '[' + { script: '원고', shoot: '촬영', upload: '업로드' }[step] + '] ' + who + ' | 릴스' +
        (run ? p2(nos[0]) + '-' + p2(nos[nos.length - 1]) : nos.map(p2).join(', '));
      plan.push(g);
    });
  });
  return plan;
}

/**
 * 사람이 캘린더에서 옮긴 앱 일정을 찾는다. 읽기만 한다.
 * 앱이 맞춘 뒤 노션 날짜도 바뀌었으면 노션이 기준이므로 건너뛴다.
 */
async function pullMoves(token, round, plan) {
  const out = [];
  await Promise.all(REEL_STEPS.filter(calendarId).map(async function (step) {
    (await listEvents(token, step, { privateExtendedProperty: 'round=' + round })).forEach(function (e) {
      const x = plan.filter(function (p) { return p.step === step && p.key === e.key; })[0];
      if (!x || !e.at || !e.date || /^\[취소\]/.test(e.title)) return;
      if (e.at === atOf(x) && e.at !== atOf(e)) out.push({ item: x, date: e.date, time: e.time });
    });
  }));
  return out;
}

/* '약속' 캘린더에서 제목에 '촬영'이 있는 일정. 앱이 넣거나 이어 둔 것도 들어 있다 */
async function shootsIn(token, from, to) {
  if (!calendarId('shoot')) return [];
  return (await listEvents(token, 'shoot', { timeMin: from + 'T00:00:00+09:00', timeMax: to + 'T23:59:59+09:00' })).filter(function (e) {
    return e.date && /촬영/.test(e.title) && !/취소/.test(e.title);
  });
}
/* 그중 사람이 직접 적은 것. 릴스와 이어 둔 것(own)도 들어 있다 */
async function ownShoots(token, from, to) {
  return (await shootsIn(token, from, to)).filter(function (e) { return !e.key || e.own; });
}

function isOff(e) { return /^\[취소\]/.test(e.title); }
/**
 * 사람이 촬영일을 직접 저장한 때, 이 회차의 캘린더 일정을 날짜가 맞는 촬영끼리 먼저 짝짓는다.
 * 함께 찍은 릴스 중 하나만 날짜를 옮기거나 다른 일정을 골라도 나머지 릴스의 일정이 따라 옮겨지지 않는다.
 */
function pairUp(list, mine, have, round) {
  const held = {};
  let free = list.filter(function (e) { return !isOff(e); });
  function take(x, e) { held[x.key] = e; free = free.filter(function (y) { return y !== e; }); }
  // 고른 일정이 이 회차의 것이 아니면 아래에서 새로 잇는다
  mine.forEach(function (x) { const e = x.event && free.filter(function (y) { return y.id === x.event; })[0]; if (e) take(x, e); });
  function exact(x, e) { return e.date === x.date && e.time === x.time; }
  // 새 날짜에 이 대표님의 촬영 일정이 이미 있으면 전 일정을 옮기지 않고 그 일정과 잇는다
  function moves(x, e) { return e.key === x.key && !(x.asked && have.some(function (y) { return sameEvent(y, x, round); })); }
  [
    function (x, e) { return e.key === x.key && exact(x, e); }, exact,
    function (x, e) { return e.key === x.key && e.date === x.date; }, function (x, e) { return e.date === x.date; }, moves,
  ].forEach(function (fits) {
    mine.forEach(function (x) {
      if (held[x.key] || x.event) return;
      const e = free.filter(function (y) { return fits(x, y); })[0];
      if (e) take(x, e);
    });
  });
  mine.forEach(function (x) {
    const e = !held[x.key] && !x.event && list.filter(function (y) { return isOff(y) && moves(x, y); })[0];
    if (e) held[x.key] = e;
  });
  return held;
}

/**
 * 이 회차의 릴스는 모두 떠났지만 다른 회차의 릴스가 아직 그날 촬영인 일정은, 옮기지 않고 그 회차로 표식을 넘긴다.
 * 넘긴 일정을 뺀 목록을 돌려준다. others: 같은 대표님의 다른 회차 촬영 [{ round, key, date, time, title }]
 */
async function handOver(token, list, mine, others) {
  const left = [];
  for (const e of list) {
    const o = !isOff(e) && !mine.some(function (x) { return x.date === e.date; }) &&
      others.filter(function (y) { return y.date === e.date && (y.time === e.time || !y.time || !e.time); })[0];
    // 그 회차에 그날 일정이 따로 있으면 함께 쓰던 일정이 아니다
    if (!o || (await listEvents(token, 'shoot', { privateExtendedProperty: 'round=' + o.round })).some(function (y) { return y.date === e.date && !isOff(y); })) { left.push(e); continue; }
    const r = await call(token, calendarId('shoot'), '/' + e.id, Object.assign(e.own ? {} : { summary: o.title }, { extendedProperties: marks(o.round, o, e.own) }), 'PATCH');
    if (!r.ok) throw fail('shoot', r.status);
  }
  return left;
}

/**
 * 회차 1개의 일정을 노션 날짜에 맞춘다. 여러 번 불러도 결과가 같다.
 * - round: 회차 표식. 앱이 넣은 일정에만 붙고, 앱은 이 표식이 있는 일정만 고친다.
 * - plan : [{ step, date, time, title, who, key }]
 * - 직접 넣은 같은 날 같은 대표님 일정이 있으면 새로 만들지 않는다. 촬영이면 그 일정에 표식을 붙여 이어 준다.
 * - 끝난 단계와 지난 날짜는 새로 넣거나 잇지 않는다. 사람이 방금 촬영일을 직접 저장한 촬영(asked)만 예외다.
 * - asked인 촬영에 event(고른 일정 ID)가 있으면 그 일정과 잇고 새로 만들지 않는다.
 * - 날짜가 합쳐져 남는 앱 일정은 지우지 않고 제목 앞에 [취소]를 붙인다.
 */
async function syncEvents(token, round, plan, others) {
  const out = { created: 0, linked: 0, moved: 0, errors: [], timed: [] };
  const calendars = {};
  REEL_STEPS.forEach(function (step) { calendars[step] = plan.filter(function (x) { return x.step === step; }); });
  await Promise.all(Object.keys(calendars).map(async function (step) {
    const mine = calendars[step];
    if (!calendarId(step)) {
      if (mine.length) out.errors.push('‘' + NAMES[step] + '’ 캘린더가 아직 연결되지 않았어요.');
      return;
    }
    try {
      const tag = ':' + step;
      // 같은 표식의 일정이 둘이면 [취소]가 아닌 것을 쓴다
      const list = (await listEvents(token, step, { privateExtendedProperty: 'round=' + round })).filter(function (e) { return e.key.slice(-tag.length) === tag; })
        .sort(function (a, b) { return (isOff(b) ? 1 : 0) - (isOff(a) ? 1 : 0); });
      const days = mine.map(function (x) { return x.date; }).sort();
      const have = days.length ? await listEvents(token, step, { timeMin: days[0] + 'T00:00:00+09:00', timeMax: days[days.length - 1] + 'T23:59:59+09:00' }) : [];
      const chosen = {};
      mine.forEach(function (x) {
        if (!x.event) return;
        chosen[x.key] = have.filter(function (e) { return e.id === x.event && e.date === x.date && /촬영/.test(e.title) && !/취소/.test(e.title) && (e.round === round || e.title.replace(/\s/g, '').indexOf(x.who) >= 0); })[0];
        if (!chosen[x.key]) throw new Error('고른 캘린더 일정이 그 사이 바뀌었어요. 촬영일을 다시 골라 주세요.');
      });
      let held = {};
      let rest = [];
      if (mine.some(function (x) { return x.asked; })) {
        const kept = await handOver(token, list, mine, others || []);
        held = pairUp(kept, mine, have, round);
        rest = kept.filter(function (e) { return !mine.some(function (x) { return held[x.key] === e; }); });
        // 이미 있는 일정의 표식부터 맞춘다. 중간에 멈춰도 표식이 겹치지 않는다
        mine.sort(function (a, b) { return (held[b.key] ? 1 : 0) - (held[a.key] ? 1 : 0); });
      } else {
        const own = {};
        list.forEach(function (e) { own[e.key] = e; });
        mine.forEach(function (x) { if (own[x.key]) held[x.key] = own[x.key]; delete own[x.key]; });
        rest = Object.keys(own).map(function (k) { return own[k]; });
      }
      for (const x of mine) {
        const old = held[x.key];
        const fresh = old && old.date === x.date && old.time === x.time && (old.own || old.title === x.title);
        if (fresh && old.at === atOf(x) && old.key === x.key) { out.linked += 1; continue; }
        const body = Object.assign(old && old.own ? {} : { summary: x.title }, { extendedProperties: marks(round, x, old && old.own) }, period(x.date, x.time));
        if (old) {
          const m = await call(token, calendarId(step), '/' + old.id, body, 'PATCH');
          if (!m.ok) throw fail(step, m.status);
          out[fresh ? 'linked' : 'moved'] += 1;
          continue;
        }
        if (!x.asked && (x.done || x.date < todayKst())) continue;
        const same = chosen[x.key] || have.filter(function (e) { return sameEvent(e, x, round); }).sort(function (a, b) {
          return (a.key ? 1 : 0) - (b.key ? 1 : 0) || (a.time === x.time ? 0 : 1) - (b.time === x.time ? 0 : 1);
        })[0];
        if (same && step === 'shoot' && !same.key) {
          // 시간은 노션에 있으면 노션을 따르고, 없으면 캘린더의 시간을 다음 확인 때 노션에 넣는다.
          // 끝난 촬영은 다음 확인에서 바꾸지 않으므로 사람이 직접 저장한 때 바로 넣는다(timed)
          const late = x.asked && !x.time && same.time;
          const m = await call(token, calendarId(step), '/' + same.id, Object.assign({ extendedProperties: marks(round, late ? Object.assign({}, x, { time: same.time }) : x, true) }, x.time && same.time !== x.time ? period(x.date, x.time) : {}), 'PATCH');
          if (!m.ok) throw fail(step, m.status);
          if (late) out.timed.push({ item: x, time: same.time });
          same.key = x.key;
          same.round = round;
        }
        if (same) { out.linked += 1; continue; }
        // 이 ID로 만든 일정을 지금 다른 촬영이 쓰고 있으면 새 ID로 만든다
        let id = '';
        for (let n = 0; !id || list.some(function (e) { return e.id === id; }); n += 1) id = crypto.createHash('sha256').update(x.key + (n ? '#' + n : '')).digest('hex').slice(0, 40);
        Object.assign(body, {
          status: 'confirmed', description: '홍프로듀싱 스케줄 앱에서 등록',
        });
        let r = await call(token, calendarId(step), '', Object.assign({ id: id }, body));
        // 409: 앱이 넣었다가 캘린더에서 지운 일정. 같은 일정을 되살린다
        if (r.status === 409) r = await call(token, calendarId(step), '/' + id, body, 'PATCH');
        if (!r.ok) throw fail(step, r.status);
        out.created += 1;
      }
      for (const e of rest) {
        if (isOff(e)) continue;
        // 직접 적은 일정은 이어 준 표식만 뗀다
        const c = await call(token, calendarId(step), '/' + e.id, e.own
          ? { extendedProperties: { private: { round: '', key: '', at: '', own: '' } } } : { summary: '[취소] ' + e.title }, 'PATCH');
        if (!c.ok) throw fail(step, c.status);
      }
    } catch (e) {
      out.errors.push(e.message);
    }
  }));
  return out;
}

/* 회차 시작일이 바뀌면 표식도 바뀐다. 이미 넣은 일정의 표식만 새 회차로 옮긴다. 날짜와 제목은 그대로 둔다 */
async function retag(token, from, to) {
  await Promise.all(REEL_STEPS.filter(calendarId).map(async function (step) {
    for (const e of await listEvents(token, step, { privateExtendedProperty: 'round=' + from })) {
      if (e.key.indexOf(from) !== 0) continue;
      const mark = { round: to, key: to + e.key.slice(from.length), at: e.at };
      if (e.own) mark.own = '1';
      const r = await call(token, calendarId(step), '/' + e.id, { extendedProperties: { private: mark } }, 'PATCH');
      if (!r.ok) throw fail(step, r.status);
    }
  }));
}

/**
 * 대표님을 삭제할 때만 쓴다. 그 대표님의 앱 일정 중 한국 시간 오늘부터 남은 것을 지운다.
 * - owner: 'round:{대표님 행 ID}:'. 표식 round와 key가 모두 이것으로 시작하는 일정만 지운다. 제목과 이름은 보지 않는다.
 *   회차를 중지하거나 지워서 [취소]로 남은 일정도 앱 일정이라 함께 지운다.
 * - 지난 일정과 직접 적은 일정(표식이 없거나 own)은 그대로 둔다. keep에 든 회차의 일정도 남긴다.
 * - 세 캘린더를 모두 읽은 뒤에 지운다. 하나라도 못 읽으면 아무것도 지우지 않는다.
 * - until이 지나면 멈추고 남은 건수(left)를 돌려준다. 다시 부르면 남은 것만 이어서 지운다.
 */
async function removeLeft(token, owner, keep, until) {
  const today = todayKst();
  const lists = await Promise.all(REEL_STEPS.filter(calendarId).map(async function (step) {
    const all = await listEvents(token, step, { timeMin: today + 'T00:00:00+09:00' });
    return { step: step, events: all.filter(function (e) {
      return e.round.indexOf(owner) === 0 && e.key.indexOf(e.round) === 0 && e.key.slice(-step.length - 1) === ':' + step &&
        !e.own && e.date >= today && keep.indexOf(e.round) < 0;
    }) };
  }));
  const out = { removed: 0, left: 0, errors: [] };
  await Promise.all(lists.map(async function (x) {
    let n = 0;
    try {
      while (n < x.events.length) {
        const r = await call(token, calendarId(x.step), '/' + x.events[n].id, null, 'DELETE');
        // 404·410: 그 사이 사람이 먼저 지운 일정
        if (!r.ok && r.status !== 404 && r.status !== 410) throw fail(x.step, r.status);
        n += 1;
        if (Date.now() > until) break;
      }
    } catch (e) {
      out.errors.push(e);
    }
    out.removed += n;
    out.left += x.events.length - n;
  }));
  return out;
}

module.exports = {
  retag: retag, removeLeft: removeLeft,
  problem: problem, SCOPE: SCOPE, NAMES: NAMES, REEL_STEPS: REEL_STEPS, calendarId: calendarId, planOf: planOf, pullMoves: pullMoves, ownShoots: ownShoots, shootsIn: shootsIn, syncEvents: syncEvents };
