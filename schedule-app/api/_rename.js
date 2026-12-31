'use strict';

/**
 * 대표님 이름 바꾸기: 클라이언트 DB 이름과 업무DB `클라이언트` 태그를 함께 바꾼다
 * - 노션 API는 선택지 이름을 바꾸지 못한다. 새 이름의 선택지를 쓰고, 옛 태그가 적힌 행을 하나씩 옮긴다.
 * - 시작할 때 `진행 요약`에 `이름변경={…}` 기록을 새 이름과 한 번에 저장하고, 모두 옮긴 뒤 지운다.
 *   중간에 멈추면 이 기록으로 이어서 옮긴다. 옛 이름을 보내면 되돌린다.
 * - 행이 많으면 { more: true, left }를 돌려주고, 화면이 같은 요청을 다시 보내 이어 간다.
 * - 태그 칸 말고는 업무 행을 바꾸지 않고, 비어 있는 태그는 채우지 않는다. 옛 선택지도 지우지 않는다.
 */

const N = require('./_notion');
const D = require('./_drive');
const L = require('./_label');

const P = N.P;
const BUDGET = 35000;
const STEP = 24;

function bad(message, status) { return Object.assign(new Error(message), { user: true, status: status || 400 }); }
function bare(id) { return String(id || '').replace(/-/g, '').toLowerCase(); }
function who(name) { return D.bareName(name).toLowerCase(); }
function fold(name) { return String(name || '').normalize('NFC').trim().toLowerCase(); }
function tagOf(page) { return N.selectName(page.properties[P.taskClientName]); }
function summaryOf(page) { return N.plainRichText(page.properties[P.clientSummary]); }

function clean(v) {
  const s = String(v == null ? '' : v).normalize('NFC').trim().replace(/\s+/g, ' ');
  if (!s) throw bad('대표님 이름을 입력해 주세요.');
  if (s.length > 40 || s.indexOf(',') >= 0) throw bad('대표님 이름은 쉼표 없이 40자까지 쓸 수 있어요.');
  if (!who(s)) throw bad('이름으로 쓸 수 있는 글자를 넣어 주세요.');
  return s;
}
function titlePatch(name, job, summary) {
  const text = N.renameRest(summary) + (job ? ' · ' + N.RENAME_MARK + JSON.stringify(job) : '');
  if (text.length > 1900) throw bad('노션 ‘진행 요약’이 너무 길어 이름을 바꾸지 못했어요. 내용을 줄이고 다시 시도해 주세요.', 409);
  const props = {};
  props[P.clientName] = N.titleProp(name);
  props[P.clientSummary] = N.richText(text);
  return props;
}
function tagged(name) { return N.queryPages('task', { property: P.taskClientName, select: { equals: name } }); }

/* 바꾸기 전에 모두 확인한다. 사람이 정해야 할 것이 있으면 아무것도 바꾸지 않고 멈춘다 */
async function plan(page, to) {
  const old = N.pageTitle(page);
  const me = who(old);
  const got = await Promise.all([N.queryPages('client', { property: P.clientName, title: { is_not_empty: true } }), L.tagNames(), L.clientLabel(old, page.id)]);
  const others = got[0].filter(function (p) { return bare(p.id) !== bare(page.id); });
  const twin = others.filter(function (p) { return fold(N.pageTitle(p)) === fold(to) || (who(to) !== me && who(N.pageTitle(p)) === who(to)); })[0];
  if (twin) throw bad('‘' + N.pageTitle(twin) + '’ 대표님이 이미 있어요. 다른 이름을 써 주세요.', 409);
  const same = others.filter(function (p) { return who(N.pageTitle(p)) === me; });
  if (same.length && (N.isEndedClient(page) || same.some(function (p) { return !N.isEndedClient(p); }))) {
    throw bad('이름이 같은 대표님 행이 더 있어요: ' + same.map(function (p) { return '‘' + N.pageTitle(p) + '’'; }).join(', ') + '. 지금 계약 중인 행이 하나일 때, 그 행에서만 이름을 바꿀 수 있어요.', 409);
  }

  const from = got[2].fresh ? '' : got[2].name;
  if (from && from !== to && fold(from) === fold(to)) throw bad('대문자·소문자만 다른 이름은 노션에서 직접 바꿔 주세요.', 409);
  for (const name of got[1]) {
    if (name === from || who(name) !== who(to)) continue;
    const n = (await tagged(name)).length;
    if (n) throw bad('업무 DB에 ‘' + name + '’ 이름이 이미 ' + n + '줄에 적혀 있어요. 같은 분인지 먼저 확인해 주세요.', 409);
  }
  if (from && from !== to) {
    const rows = await tagged(from);
    const mine = {};
    [page].concat(same).forEach(function (p) { mine[bare(p.id)] = true; });
    const byId = {};
    rows.forEach(function (p) { byId[bare(p.id)] = p; });
    const ownTag = who(from) === me;
    const other = rows.filter(function (p) {
      const top = byId[bare(N.relationIds(p.properties[P.taskParent])[0])] || p;
      const links = N.relationIds(p.properties[P.taskClientLink]).concat(N.relationIds(top.properties[P.taskClientLink])).map(bare);
      // 여러 대표님이 함께 쓴 원고는 연결이 여럿이다. 태그가 이 대표님 이름이면 이 대표님 줄로 본다
      if (links.length) return ownTag ? !links.some(function (id) { return mine[id]; }) : !links.every(function (id) { return mine[id]; });
      return !ownTag || !!N.selectName(top.properties[P.taskSample]);
    });
    if (other.length) throw bad('업무 DB의 ‘' + from + '’ 이름이 다른 대표님 업무나 샘플 원고 ' + other.length + '줄에도 적혀 있어요. 노션에서 먼저 나눠 주세요.', 409);
  }
  return {
    from: from, set: to, name: to, back: old,
    // 이 웹사이트에 등록된 지난 계약 행도 괄호 앞 이름을 함께 바꾼다
    sibs: same.filter(function (p) { return N.hasMarker(p, P.clientSummary) && /\([^()]*\)\s*$/.test(N.pageTitle(p)); }).map(function (p) {
      const t = N.pageTitle(p);
      return [p.id, to + ' ' + /\([^()]*\)\s*$/.exec(t)[0].trim(), t];
    }),
  };
}

async function begin(page, job) {
  let summary = N.renameRest(summaryOf(page));
  // 노출 목록은 이름으로 찾으므로, 지금 보이는 대표님은 이름이 바뀌어도 보이게 표시해 둔다
  if (N.isLiveClient(page) && summary.indexOf(N.SHOW_MARK) < 0) summary += ' · ' + N.SHOW_MARK;
  const props = titlePatch(job.name, job, summary);
  // 드라이브 폴더는 이름으로 찾으므로, 저장된 주소가 없으면 바꾸기 전에 찾아 적어 둔다
  const link = page.properties[P.clientFolder];
  const cfg = D.driveConfig();
  if (cfg && !(link && link.url) && who(job.name) !== who(job.back)) {
    const id = await D.ownFolderId(await D.accessToken(cfg), '', D.bareName(job.back)).catch(function () { return ''; });
    if (id) props[P.clientFolder] = { url: 'https://drive.google.com/drive/folders/' + id };
  }
  await N.updatePage(page.id, props);
}
function flip(job) {
  return { from: job.set, set: job.from, name: job.back, back: job.name, sibs: job.sibs.map(function (s) { return [s[0], s[2], s[1]]; }) };
}

async function rename(client, body) {
  const until = Date.now() + BUDGET;
  const to = clean(body.to);
  let page = await N.getPage(client.id);
  let job = N.renameJob(summaryOf(page));
  if (!job) {
    if (N.pageTitle(page) === to) return { name: to };
    job = await plan(page, to);
    await begin(page, job);
  } else if (to === job.back) {
    job = flip(job);
    await N.updatePage(page.id, titlePatch(job.name, job, summaryOf(page)));
  } else if (to !== job.name) {
    throw bad('‘' + job.back + '’에서 ‘' + job.name + '’(으)로 바꾸던 일이 남아 있어요. 먼저 마치거나 원래 이름으로 되돌려 주세요.', 409);
  }

  const done = {};
  const moving = job.from && job.set && job.from !== job.set;
  while (moving && (await L.tagNames()).indexOf(job.from) >= 0) {
    // 방금 옮긴 행이 조회에 잠시 남을 수 있어, 이번에 옮긴 행은 다시 세지 않는다
    const rows = (await tagged(job.from)).filter(function (p) { return !done[p.id]; });
    if (!rows.length) break;
    for (let i = 0; i < rows.length; i += STEP) {
      if (Date.now() > until) return { more: true, left: rows.length - i, name: job.name };
      // 새 선택지가 겹쳐 생기지 않게 첫 묶음은 한 줄부터 저장한다
      const part = rows.slice(i, i + STEP);
      const errors = [];
      const move = async function (p) {
        const patch = {};
        patch[P.taskClientName] = N.selectProp(job.set);
        try { await N.updatePage(p.id, patch); done[p.id] = true; } catch (e) { errors.push(e); }
      };
      await move(part[0]);
      if (!errors.length) await N.runWithConcurrency(part.slice(1), 3, move);
      if (errors.length) throw errors[0];
      // 다른 화면에서 되돌리기를 눌렀으면 여기서 멈춘다
      const now = N.renameJob(summaryOf(await N.getPage(client.id)));
      if (!now || now.name !== job.name) throw bad('다른 화면에서 이름을 바꾸고 있어요. 새로고침해서 확인해 주세요.', 409);
    }
  }
  for (const s of job.sibs) {
    const props = {};
    props[P.clientName] = N.titleProp(s[1]);
    await N.updatePage(s[0], props);
  }
  page = await N.getPage(client.id);
  const now = N.renameJob(summaryOf(page));
  if (now && now.name === job.name) await N.updatePage(client.id, titlePatch(job.name, null, summaryOf(page)));
  return { name: job.name };
}

module.exports = { rename: rename };
