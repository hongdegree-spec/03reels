'use strict';

/**
 * /api/fields — 샘플 원고 분야 관리 (업무DB `샘플 분야` 칸)
 * - GET  : 분야마다 남은 샘플·사용 중인 샘플 편수와 숨김 여부
 * - POST {do, name, to}
 *   add    : 분야를 추가한다
 *   rename : 이름을 바꾼다. 그 분야의 릴스를 모두 새 이름으로 옮긴 뒤 옛 이름을 뺀다
 *   hide·show : 회차 시작 창에서 숨기거나 다시 보인다
 *   remove : 샘플이 1편도 없을 때만 지운다
 */

const N = require('./_notion');
const S = require('./_samples');
const P = N.P;

function bad(message, status) { return Object.assign(new Error(message), { user: true, status: status || 400 }); }
function clean(v) {
  const s = String(v == null ? '' : v).trim().replace(/\s+/g, ' ');
  if (!s) throw bad('분야 이름을 입력해 주세요.');
  if (s.length > 20 || s.indexOf(',') !== -1) throw bad('분야 이름은 쉼표 없이 20자까지 쓸 수 있어요.');
  return s;
}
function keep(o) { return { id: o.id, name: o.name, color: o.color }; }

async function list() {
  const got = await Promise.all([S.options(), S.tops(), S.hiddenRows()]);
  const off = got[2].map(function (p) { return S.keyOf(p).slice(S.HIDE.length); });
  return { fields: got[0].map(function (o) {
    const own = got[1].filter(function (p) { return S.fieldOf(p) === o.name; });
    const left = own.filter(function (p) { return !S.whyNot(p); }).length;
    return { name: o.name, left: left, used: own.length - left, hidden: off.indexOf(o.name) >= 0 };
  }) };
}

async function change(body) {
  const name = clean(body.name);
  const all = await S.options();
  const has = function (n) { return all.some(function (o) { return o.name === n; }); };
  if (body['do'] === 'add') {
    if (has(name)) throw bad('이미 있는 분야예요.', 409);
    await S.saveOptions(all.map(keep).concat([{ name: name }]));
    return;
  }
  if (!has(name)) throw bad('노션에서 이 분야를 찾지 못했어요. 새로고침해서 확인해 주세요.', 404);
  const rows = (await S.hiddenRows()).filter(function (p) { return S.keyOf(p) === S.HIDE + name; });
  if (body['do'] === 'hide') {
    if (rows.length) return;
    const props = {};
    props[P.taskTitle] = N.titleProp('샘플 분야 숨김 · ' + name);
    props[P.taskStatus] = N.selectProp('완료');
    props[P.taskGenKey] = N.richText(S.HIDE + name);
    await N.createPage('task', props);
    return;
  }
  if (body['do'] === 'show') {
    for (const p of rows) await N.archivePage(p.id);
    return;
  }
  if (body['do'] === 'remove') {
    // 하위 행에 적힌 것까지 본다. 선택지를 지우면 노션이 그 값을 모두 비우기 때문이다
    if ((await N.queryPages('task', { property: P.taskSample, select: { equals: name } })).length) throw bad('이 분야에 샘플이 있어 지울 수 없어요. 숨기기를 써 주세요.', 409);
    await S.saveOptions(all.filter(function (o) { return o.name !== name; }).map(keep));
    for (const p of rows) await N.archivePage(p.id);
    return;
  }
  if (body['do'] === 'rename') {
    const to = clean(body.to);
    if (to === name) return;
    if (has(to) && body.resume !== true) throw bad('이미 있는 분야예요.', 409);
    if (!has(to)) await S.saveOptions(all.map(keep).concat([{ name: to }]));
    const errors = [];
    const used = await N.queryPages('task', { property: P.taskSample, select: { equals: name } });
    await N.runWithConcurrency(used, 3, async function (p) {
      const patch = {};
      patch[P.taskSample] = N.selectProp(to);
      try { await N.updatePage(p.id, patch); } catch (e) { errors.push(e.message); }
    });
    // 못 옮긴 릴스가 있으면 옛 이름을 남긴다. 다시 누르면 이어서 옮긴다
    if (errors.length) throw Object.assign(bad('일부 릴스의 분야를 바꾸지 못했어요. 다시 눌러 주세요. (' + errors[0] + ')', 502), { resume: true });
    for (const p of rows) {
      const patch = {};
      patch[P.taskTitle] = N.titleProp('샘플 분야 숨김 · ' + to);
      patch[P.taskGenKey] = N.richText(S.HIDE + to);
      await N.updatePage(p.id, patch);
    }
    await S.saveOptions((await S.options()).filter(function (o) { return o.name !== name; }).map(keep));
    return;
  }
  throw bad('어떤 일을 할지 알 수 없는 요청이에요.');
}

module.exports = async function handler(req, res) {
  const method = (req.method || 'GET').toUpperCase();
  try {
    if (method !== 'GET' && method !== 'POST') {
      res.setHeader('Allow', 'GET, POST');
      return N.send(res, 405, { ok: false, error: 'GET·POST 요청만 지원해요.' });
    }
    if (!N.notionConfig().token) return N.send(res, 503, { ok: false, configured: false, error: N.NOT_CONFIGURED_MSG });
    if (method === 'POST') await change(N.readJson(req));
    return N.send(res, 200, Object.assign({ ok: true }, await list()));
  } catch (err) {
    if (err && err.user) return N.send(res, err.status, { ok: false, error: err.message, resume: err.resume });
    const mapped = N.errorPayload(err);
    return N.send(res, mapped.status, mapped.payload);
  }
};
