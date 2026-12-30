'use strict';

/**
 * 릴스 드라이브 폴더: 원고가 끝난 릴스에 `번호_주제` 폴더를 하나 만들고 상위 릴스 `결과 링크`에 주소를 저장한다.
 * 이미 저장된 주소나 같은 번호 폴더가 있으면 새로 만들지 않고 그 폴더를 쓴다. 여러 번 불러도 결과가 같다.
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
  if (!root) throw bad('드라이브에서 ' + client.name + ' 대표님 폴더를 찾지 못했어요. 노션 클라이언트 DB의 ‘드라이브 폴더’에 주소를 넣어 주세요.', 502);
  return { token: token, root: root, have: await D.childFolders(token, root) };
}

async function linkFolder(box, parent) {
  const no = reelNo(parent);
  const link = parent.properties[P.taskResult];
  const saved = N.folderUrl(link);
  if (saved) {
    const old = box.have.filter(function (d) { return d.id === D.folderIdOf(saved); })[0];
    return { id: parent.id, no: no, name: old ? old.name : '', url: saved };
  }
  if (!no) throw bad('릴스 번호를 찾지 못해 드라이브 폴더를 만들지 않았어요.', 409);
  if (link && link.url) throw bad('릴스' + String(no).padStart(2, '0') + '의 ‘결과 링크’에 다른 주소가 있어 바꾸지 않았어요.', 409);
  const same = box.have.filter(function (d) { return D.leadNo(d.name) === no; })[0];
  const topic = N.plainRichText(parent.properties[P.taskTopic]).replace(/[\\/:*?"<>|\s]+/g, ' ').trim().slice(0, 60);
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

module.exports = { openClient: openClient, linkFolder: linkFolder, forScript: forScript };
