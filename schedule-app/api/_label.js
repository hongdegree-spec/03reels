'use strict';

/**
 * 업무DB `클라이언트`(select) 칸에 적을 대표님 이름
 * - 이미 있는 선택지 중 같은 분의 이름을 그대로 쓴다. `대표님` 뒤 글자·괄호·띄어쓰기 차이는 같은 이름으로 본다.
 * - 없으면 그 대표님의 지난 릴스에 적힌 이름을 쓰고, 그것도 없으면 클라이언트 DB의 이름 그대로 새 선택지가 된다(노션이 저장할 때 만든다).
 */

const N = require('./_notion');
const D = require('./_drive');

function pickLabel(name, options) {
  const text = String(name || '').normalize('NFC').trim();
  if (!text) return '';
  const key = D.bareName(text).toLowerCase();
  const same = options.filter(function (o) { return String(o).normalize('NFC').trim() === text; })[0] ||
    options.filter(function (o) { return key && D.bareName(o).toLowerCase() === key; })[0];
  // 노션 선택지 이름에는 쉼표를 쓸 수 없다
  return same || text.replace(/\s*,\s*/g, ' ').slice(0, 100);
}
async function tagNames() {
  const cfg = N.notionConfig();
  const db = await N.notionRequest(cfg.usesDataSources ? '/data_sources/' + cfg.taskDsId : '/databases/' + cfg.taskDbId);
  const prop = db && db.properties && db.properties[N.P.taskClientName];
  return ((prop && prop.select && prop.select.options) || []).map(function (o) { return o.name; });
}
/* { name, fresh }. fresh면 아직 없는 선택지라, 여러 행을 한꺼번에 만들기 전에 1행을 먼저 만들어야 한다 */
async function clientLabel(name, clientId) {
  const options = await tagNames();
  const label = pickLabel(name, options);
  if (!label || options.indexOf(label) >= 0) return { name: label, fresh: false };
  // 이름이 다른 선택지를 써 온 대표님이면 그 선택지를 이어 쓴다. 샘플 릴스의 칸에는 분야 이름이 적혀 있어 보지 않는다
  const reels = clientId ? await N.queryPages('task', { and: [{ property: N.P.taskClientLink, relation: { contains: clientId } }, { property: N.P.taskClientName, select: { is_not_empty: true } }] }) : [];
  const used = reels.filter(function (p) { return /^릴스\s*_?\s*\d+/.test(N.pageTitle(p)) && !N.selectName(p.properties[N.P.taskSample]); })
    .sort(function (a, b) { return String(b.created_time).localeCompare(String(a.created_time)); })[0];
  return used ? { name: N.selectName(used.properties[N.P.taskClientName]), fresh: false } : { name: label, fresh: true };
}

module.exports = { tagNames: tagNames, pickLabel: pickLabel, clientLabel: clientLabel };
