'use strict';

/**
 * /api/connect — 노션에 이미 있는 릴스를 화면으로 가져온다
 * - GET  ?client_id= : 이 대표님에게 연결됐지만 화면에 아직 없는 릴스 목록
 * - POST {client_id, ids} : 고른 릴스와 그 하위 단계 행의 `일정 규칙` 끝에 [웹앱등록] 표시만 덧붙인다.
 *   날짜·상태·회차·본문은 바꾸지 않는다.
 */

const N = require('./_notion');

const P = N.P;
function bad(message, status) { return Object.assign(new Error(message), { user: true, status: status || 400 }); }
function norm(id) { return String(id || '').replace(/-/g, '').toLowerCase(); }
function reelNo(page) { return Number((/^릴스\s*_?\s*(\d+)/.exec(N.pageTitle(page)) || [])[1] || 0); }

async function loadReels(clientId) {
  if (!/^[0-9a-f]{32}$/.test(norm(clientId))) throw bad('대표님 정보를 찾지 못했어요.');
  const client = await N.getPage(clientId);
  if (!client || client.archived || client.in_trash || !N.hasMarker(client, P.clientSummary)) throw bad('이 앱에서 관리하는 대표님이 아니에요.', 403);
  const tops = (await N.queryPages('task', { and: [
    { property: P.taskClientLink, relation: { contains: client.id } },
    { property: P.taskParent, relation: { is_empty: true } },
  ] })).filter(N.isReel);
  const kids = {};
  // 하위 단계 행에는 대표님 연결이 없을 수 있어 상위 릴스로 찾는다
  for (let i = 0; i < tops.length; i += 50) {
    const rows = await N.queryPages('task', { or: tops.slice(i, i + 50).map(function (p) {
      return { property: P.taskParent, relation: { contains: p.id } };
    }) });
    rows.forEach(function (k) {
      const top = norm(N.relationIds(k.properties[P.taskParent])[0]);
      (kids[top] = kids[top] || []).push(k);
    });
  }
  return tops.map(function (p) {
    const own = kids[norm(p.id)] || [];
    return { page: p, steps: own, missing: [p].concat(own).filter(function (x) { return !N.hasMarker(x, P.taskRule); }) };
  }).filter(function (r) { return r.missing.length; });
}

async function list(res, clientId) {
  const reels = (await loadReels(clientId)).map(function (r) {
    const t = N.mapTaskPage(r.page);
    return { id: t.id, no: reelNo(r.page), topic: t.topic, round: t.round, round_start: t.round_start, round_end: t.round_end, status: t.status, steps: r.steps.length, notion_url: t.notion_url };
  });
  reels.sort(function (a, b) { return b.no - a.no; });
  return N.send(res, 200, { ok: true, reels: reels });
}

async function connect(res, body) {
  const want = new Set((Array.isArray(body.ids) ? body.ids : []).map(norm));
  if (!want.size || want.size > 20) throw bad('가져올 릴스를 1편부터 20편까지 골라 주세요.');
  const picked = (await loadReels(body.client_id)).filter(function (r) { return want.has(norm(r.page.id)); });
  let errors = 0;
  await N.runWithConcurrency(picked, 2, async function (r) {
    try {
      // 하위 단계부터 표시한다. 중간에 멈추면 상위 릴스가 목록에 남아 다시 고를 수 있다
      for (const x of r.missing.slice().reverse()) {
        const rule = (N.withoutWait(N.plainRichText(x.properties[P.taskRule])) + '\n' + N.MARKER).trim();  // 앱에서 빠져 있던 동안의 일은 알 수 없다
        if (rule.length > 1900) throw new Error('일정 규칙이 너무 길어요.');  // 원래 글이 잘리지 않게 한다
        const patch = {};
        patch[P.taskRule] = N.richText(rule);
        await N.updatePage(x.id, patch);
      }
    } catch (e) { errors += 1; }
  });
  if (errors) throw bad(errors + '편은 가져오지 못했어요. 다시 누르면 남은 것만 이어서 가져와요.', 502);
  return N.send(res, 200, { ok: true, connected: picked.length });
}

module.exports = async function handler(req, res) {
  const method = (req.method || 'GET').toUpperCase();
  try {
    if (method !== 'GET' && method !== 'POST') {
      res.setHeader('Allow', 'GET, POST');
      return N.send(res, 405, { ok: false, error: 'GET·POST 요청만 지원해요.' });
    }
    if (!N.notionConfig().token) return N.send(res, 503, { ok: false, configured: false, error: N.NOT_CONFIGURED_MSG });
    return method === 'GET' ? await list(res, (req.query || {}).client_id) : await connect(res, N.readJson(req));
  } catch (err) {
    if (err && err.user) return N.send(res, err.status, { ok: false, error: err.message });
    const mapped = N.errorPayload(err);
    return N.send(res, mapped.status, mapped.payload);
  }
};
