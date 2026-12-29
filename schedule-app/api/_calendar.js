'use strict';

/**
 * 구글 캘린더 도우미 (외부 npm 의존성 없음)
 * - 연장 등록으로 만든 회차의 일정을 넣고, 날짜가 바뀌면 앱이 넣은 일정만 옮긴다.
 * - 직접 넣은 일정은 고치지 않고, 어떤 일정도 지우지 않는다.
 * - 규칙: schedule-system/docs/05-sync-and-data-rules.md 5절
 */

const crypto = require('crypto');

const SCOPE = 'https://www.googleapis.com/auth/calendar.events';
const NAMES = { script: '원고', shoot: '약속', upload: '회사업무' };
const ENVS = { script: 'GOOGLE_CALENDAR_SCRIPT_ID', shoot: 'GOOGLE_CALENDAR_SHOOT_ID', upload: 'GOOGLE_CALENDAR_UPLOAD_ID' };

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

/**
 * 회차 1개의 일정을 노션 날짜에 맞춘다. 여러 번 불러도 결과가 같다.
 * - round: 회차 표식. 앱이 넣은 일정에만 붙고, 앱은 이 표식이 있는 일정만 고친다.
 * - plan : [{ step, date, time, title, who, key }]
 * - 직접 넣은 같은 날 같은 대표님 일정이 있으면 새로 만들지 않는다.
 * - 날짜가 합쳐져 남는 앱 일정은 지우지 않고 제목 앞에 [취소]를 붙인다.
 */
async function syncEvents(token, round, plan) {
  const out = { created: 0, linked: 0, moved: 0, errors: [] };
  const calendars = {};
  Object.keys(NAMES).forEach(function (step) { calendars[step] = plan.filter(function (x) { return x.step === step; }); });
  await Promise.all(Object.keys(calendars).map(async function (step) {
    const mine = calendars[step];
    if (!calendarId(step)) {
      if (mine.length) out.errors.push('‘' + NAMES[step] + '’ 캘린더가 아직 연결되지 않았어요.');
      return;
    }
    try {
      const tag = ':' + step;
      const own = {};
      (await listEvents(token, step, { privateExtendedProperty: 'round=' + round })).forEach(function (e) {
        if (e.key.slice(-tag.length) === tag) own[e.key] = e;
      });
      const days = mine.map(function (x) { return x.date; }).sort();
      const have = days.length ? await listEvents(token, step, { timeMin: days[0] + 'T00:00:00+09:00', timeMax: days[days.length - 1] + 'T23:59:59+09:00' }) : [];
      for (const x of mine) {
        const old = own[x.key];
        delete own[x.key];
        if (old && old.date === x.date && old.time === x.time && old.title === x.title) { out.linked += 1; continue; }
        const body = Object.assign({ summary: x.title }, period(x.date, x.time));
        if (old) {
          const m = await call(token, calendarId(step), '/' + old.id, body, 'PATCH');
          if (!m.ok) throw fail(step, m.status);
          out.moved += 1;
          continue;
        }
        const same = have.some(function (e) {
          return !e.key && e.date === x.date && e.title.indexOf(x.who) >= 0 && !/취소/.test(e.title) && (step !== 'shoot' || /촬영/.test(e.title));
        });
        if (same) { out.linked += 1; continue; }
        const id = crypto.createHash('sha256').update(x.key).digest('hex').slice(0, 40);
        Object.assign(body, {
          status: 'confirmed', description: '홍프로듀싱 스케줄 앱에서 등록',
          extendedProperties: { private: { round: round, key: x.key } },
        });
        let r = await call(token, calendarId(step), '', Object.assign({ id: id }, body));
        // 409: 앱이 넣었다가 캘린더에서 지운 일정. 같은 일정을 되살린다
        if (r.status === 409) r = await call(token, calendarId(step), '/' + id, body, 'PATCH');
        if (!r.ok) throw fail(step, r.status);
        out.created += 1;
      }
      for (const key of Object.keys(own)) {
        if (/^\[취소\]/.test(own[key].title)) continue;
        const c = await call(token, calendarId(step), '/' + own[key].id, { summary: '[취소] ' + own[key].title }, 'PATCH');
        if (!c.ok) throw fail(step, c.status);
      }
    } catch (e) {
      out.errors.push(e.message);
    }
  }));
  return out;
}

module.exports = { SCOPE: SCOPE, NAMES: NAMES, syncEvents: syncEvents };
