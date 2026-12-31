'use strict';

/**
 * 릴스 드라이브 폴더: 원고가 끝난 릴스에 `번호_주제` 폴더를 하나 만들고 상위 릴스 `결과 링크`에 주소를 저장한다.
 * 이미 저장된 주소나 번호와 주제가 맞는 폴더가 있으면 새로 만들지 않고 그 폴더를 쓴다. 여러 번 불러도 결과가 같다.
 * 회차를 등록하며 릴스 번호가 바뀌면 이미 있는 폴더의 번호도 맞춘다(alignNumbers).
 */

const N = require('./_notion');
const D = require('./_drive');

const P = N.P;
function bad(message, status) { return Object.assign(new Error(message), { user: true, status: status || 400 }); }
function reelNo(page) { return Number((/^릴스\s*_?\s*(\d+)/.exec(N.pageTitle(page)) || [])[1] || 0); }

/* 대표님 폴더와 그 안의 폴더 목록 */
async function openClient(cfg, client) {
  const token = await D.accessToken(cfg, D.WRITE_SCOPE);
  const root = await D.ownFolderId(token, client.folderUrl, client.name);
  if (!root) throw Object.assign(bad('드라이브에서 ' + client.name + ' 대표님 폴더를 찾지 못했어요. 노션 클라이언트 DB의 ‘드라이브 폴더’에 주소를 넣어 주세요.', 502), { missing: true });
  return { token: token, root: root, have: await D.childFolders(token, root) };
}

/* 폴더 이름에 주제가 없거나(번호만, 주제미정) 릴스 주제가 비어 있으면 번호만 보고 맞다고 본다 */
function fits(topic, name) {
  const rest = name.replace(/^\D{0,3}\d+[\s_.-]*/, '').replace(/주제\s*미정/, '').trim();
  // 비교할 낱말이 없는 이름(‘편집중’ 등)도 번호만 본다
  return !D.related(topic, topic) || !D.related(rest, rest) || D.related(topic, rest);
}
/* 폴더 이름 앞의 릴스 번호만 바꾼다. 날짜처럼 릴스 번호가 아닌 숫자로 시작하면 '' */
function withNo(name, no, was) {
  const m = /^(릴스\s*_?\s*|\D?)(\d{1,2})(?!\d|\s*[월일년차편])/.exec(name);
  // ‘3분 스트레칭’처럼 숫자가 주제인 이름은 건드리지 않는다
  if (m && (/^([\s_.)\]-]|$)/.test(name.slice(m[0].length)) || Number(m[2]) === was)) return m[2] === '99' || /최종/.test(name) ? '' : m[1] + String(no).padStart(2, '0') + name.slice(m[0].length);
  return /^\D{0,3}\d/.test(name) ? '' : String(no).padStart(2, '0') + '_' + name;
}
/* 이 릴스의 폴더: 노션에 저장된 폴더이거나, 전 번호(또는 지금 번호)와 주제가 모두 맞는 폴더. 없거나 애매하면 null */
function wasNo(parent) {
  const m = N.WAS_NO.exec(N.plainRichText(parent.properties[P.taskRule]));
  return m ? Number(m[1]) : null;
}
function dirOf(box, parent, used) {
  const saved = D.folderIdOf(N.folderUrl(parent.properties[P.taskResult]));
  if (saved) return box.have.filter(function (d) { return d.id === saved; })[0] || null;
  const was = wasNo(parent);
  const topic = N.plainRichText(parent.properties[P.taskTopic]);
  if (was === null || !topic) return null;
  return box.have.filter(function (d) { return !used[d.id] && [reelNo(parent), was].indexOf(D.dirNo(d.name)) >= 0 && D.related(topic, d.name); })
    .sort(function (a, b) { return D.cover(topic, b.name) - D.cover(topic, a.name); })[0] || null;
}
/**
 * 회차에 넣은 릴스의 드라이브 폴더 번호를 노션 번호에 맞춘다.
 * 여러 대표님이 함께 쓰는 폴더 안은 바꾸지 않는다. found: 릴스마다 찾은 폴더(이름을 못 바꿨어도 새로 만들지 않고 연결한다)
 */
async function alignNumbers(box, parents) {
  const out = { done: [], errors: [], found: {} };
  const used = {};
  const jobs = [];
  parents.forEach(function (p) {
    const id = D.folderIdOf(N.folderUrl(p.properties[P.taskResult]));
    if (id) used[id] = true;
  });
  parents.forEach(function (p) {
    if (N.selectName(p.properties[P.taskStatus]) === '완료') return; // 끝난 릴스는 그대로 둔다
    const no = reelNo(p);
    const dir = dirOf(box, p, used);
    if (!N.isReel(p) || !dir) return;
    used[dir.id] = true;
    out.found[p.id] = dir;
    const name = withNo(dir.name, no, wasNo(p));
    if (name && D.dirNo(dir.name) !== no) jobs.push({ id: p.id, no: no, dir: dir, name: name });
  });
  if (!jobs.length || await D.isShared(box.token, box.root)) return out;
  for (const j of jobs) {
    try {
      await D.renameFolder(box.token, j.dir.id, j.name);
      out.done.push({ id: j.id, no: j.no, name: j.name, url: 'https://drive.google.com/drive/folders/' + j.dir.id, was: j.dir.name });
      j.dir.name = j.name;
    } catch (e) { out.errors.push(e.message); }
  }
  return out;
}

async function linkFolder(box, parent, found) {
  const no = reelNo(parent);
  const link = parent.properties[P.taskResult];
  const saved = N.folderUrl(link);
  if (saved) {
    const old = box.have.filter(function (d) { return d.id === D.folderIdOf(saved); })[0];
    return { id: parent.id, no: no, name: old ? old.name : '', url: saved };
  }
  if (!N.isReel(parent)) throw bad('릴스 번호를 찾지 못해 드라이브 폴더를 만들지 않았어요.', 409);
  if (link && link.url) throw bad('릴스' + String(no).padStart(2, '0') + '의 ‘결과 링크’에 다른 주소가 있어 바꾸지 않았어요.', 409);
  const topic = N.plainRichText(parent.properties[P.taskTopic]).replace(/[\\/:*?"<>|\s]+/g, ' ').trim().slice(0, 60);
  // 번호를 다시 매기면 다른 릴스의 폴더와 번호가 겹칠 수 있어, 주제까지 맞는 폴더만 쓴다. 테스트(00)는 번호로 구분되지 않아 주제가 꼭 맞아야 한다
  const same = found || dirOf(box, parent, {}) || box.have.filter(function (d) { return D.dirNo(d.name) === no && (no ? fits(topic, d.name) : D.related(topic, d.name)); })
    .sort(function (a, b) { return D.cover(topic, b.name) - D.cover(topic, a.name); })[0];
  const dir = same || await D.createFolder(box.token, box.root, String(no).padStart(2, '0') + '_' + (topic || '주제미정'));
  const url = 'https://drive.google.com/drive/folders/' + dir.id;
  const patch = {};
  patch[P.taskResult] = { url: url };
  await N.updatePage(parent.id, patch);
  return { id: parent.id, no: no, name: dir.name, url: url, existed: !!same };
}

/* 원고를 끝낸 릴스 한 편. 구글 연결이 없거나 이 앱의 릴스가 아니면 null */
async function forScript(parentId) {
  const cfg = D.driveConfig();
  if (!cfg || !parentId) return null;
  const parent = await N.getPage(parentId);
  if (!parent || parent.archived || parent.in_trash || !N.hasMarker(parent, P.taskRule)) return null;
  const saved = N.folderUrl(parent.properties[P.taskResult]);
  if (saved) return { id: parent.id, url: saved };
  const cid = N.relationIds(parent.properties[P.taskClientLink])[0];
  const page = cid && await N.getPage(cid);
  if (!page || page.archived || page.in_trash || !N.hasMarker(page, P.clientSummary)) return null;
  const client = { name: D.bareName(N.pageTitle(page)), folderUrl: N.folderUrl(page.properties[P.clientFolder]) };
  return linkFolder(await openClient(cfg, client), parent);
}

module.exports = { openClient: openClient, linkFolder: linkFolder, forScript: forScript, alignNumbers: alignNumbers };
