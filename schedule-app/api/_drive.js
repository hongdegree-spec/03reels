'use strict';

/**
 * 구글 드라이브 도우미 (외부 npm 의존성 없음)
 * - 읽기 권한 범위는 drive.metadata.readonly: 파일 이름·만든 날·링크만 읽고 본문은 읽을 수 없다.
 * - 쓰기는 두 가지뿐이다: 원고를 완료할 때 빈 릴스 폴더를 만드는 createFolder, 회차를 등록할 때 릴스 폴더의 번호를 맞추는 renameFolder(2027-01-01 사용자 결정).
 *   이동·삭제 코드는 두지 않는다.
 * - 규칙: schedule-system/docs/02-page-todo-urgent.md 2-7절, 5절
 */

const crypto = require('crypto');

const SCOPE = 'https://www.googleapis.com/auth/drive.metadata.readonly';
const WRITE_SCOPE = 'https://www.googleapis.com/auth/drive';
const FOLDER = 'application/vnd.google-apps.folder';
const GDOC = 'application/vnd.google-apps.document';
const CLIENTS_FOLDER_NAME = '01클라이언트';

function driveConfig() {
  const raw = String(process.env.GOOGLE_SERVICE_ACCOUNT_JSON || '').trim();
  if (!raw) return null;
  try {
    const key = JSON.parse(raw);
    if (key.client_email && key.private_key) return { email: key.client_email, key: String(key.private_key).replace(/\\n/g, '\n') };
  } catch (e) {
    // 아래에서 같은 안내로 처리
  }
  throw Object.assign(new Error('드라이브 연결 키 형식이 올바르지 않아요. 환경변수를 확인해 주세요.'), { status: 502 });
}

const cache = {};
async function accessToken(cfg, scope) {
  const want = scope || SCOPE;
  const cached = cache[want];
  const now = Math.floor(Date.now() / 1000);
  if (cached && cached.email === cfg.email && cached.exp - 60 > now) return cached.token;
  const b64 = function (o) { return Buffer.from(JSON.stringify(o)).toString('base64url'); };
  const aud = 'https://oauth2.googleapis.com/token';
  const head = b64({ alg: 'RS256', typ: 'JWT' }) + '.' + b64({ iss: cfg.email, scope: want, aud: aud, iat: now, exp: now + 3600 });
  const sig = crypto.sign('RSA-SHA256', Buffer.from(head), cfg.key).toString('base64url');
  const resp = await fetch(aud, {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ grant_type: 'urn:ietf:params:oauth:grant-type:jwt-bearer', assertion: head + '.' + sig }).toString(),
  });
  const j = await resp.json().catch(function () { return {}; });
  if (!resp.ok || !j.access_token) throw Object.assign(new Error('구글에 연결하지 못했어요. 연결 키를 확인해 주세요.'), { status: 502 });
  cache[want] = { email: cfg.email, token: j.access_token, exp: now + (j.expires_in || 3600) };
  return j.access_token;
}

async function listFiles(token, q) {
  const out = [];
  let next = '';
  for (let i = 0; i < 10; i += 1) {
    const url = 'https://www.googleapis.com/drive/v3/files?' + new URLSearchParams(Object.assign({
      q: '(' + q + ') and trashed = false',
      pageSize: '1000',
      fields: 'nextPageToken,files(id,name,mimeType,createdTime,modifiedTime,md5Checksum,webViewLink,parents)',
      supportsAllDrives: 'true',
      includeItemsFromAllDrives: 'true',
    }, next ? { pageToken: next } : {})).toString();
    const resp = await fetch(url, { headers: { Authorization: 'Bearer ' + token } });
    const j = await resp.json().catch(function () { return {}; });
    if (!resp.ok) throw Object.assign(new Error('드라이브 목록을 읽지 못했어요 (HTTP ' + resp.status + ').'), { status: 502 });
    (j.files || []).forEach(function (f) { out.push(f); });
    next = j.nextPageToken || '';
    if (!next) break;
  }
  return out;
}

function kst(iso) {
  const t = new Date(iso);
  return isNaN(t.getTime()) ? '' : new Date(t.getTime() + 9 * 3600000).toISOString().slice(0, 16).replace('T', ' ');
}
function slim(f, path) {
  const url = String(f.webViewLink || '');
  return {
    // sig: 파일 내용의 표시. 같은 이름으로 덮어써도 바뀌고, 이름만 고치거나 복사하면 그대로다
    id: f.id, sig: String(f.md5Checksum || f.id || '').slice(0, f.md5Checksum ? 10 : 60), name: String(f.name || '이름 없음').normalize('NFC'), mime: f.mimeType || '',
    url: /^https:\/\/(drive|docs)\.google\.com\//.test(url) ? url : '', // 덮어쓴 영상은 만든 날이 그대로라 고친 날까지 본다
    at: [kst(f.createdTime), /^video\//.test(f.mimeType || '') ? kst(f.modifiedTime) : ''].sort()[1], path: path,
  };
}

/* 대표님 폴더 안을 단계별로 읽는다. 작업용 폴더는 들어가지 않는다 */
const SKIP = /템플릿|프로젝트|premiere|\.prv|media cache|자료|레퍼런스|참고|^old$/i;
async function readTree(token, rootId) {
  const dirs = [];
  const files = [];
  let level = [{ id: rootId, path: [] }];
  for (let depth = 0; depth < 4 && level.length; depth += 1) {
    const byId = {};
    level.forEach(function (d) { byId[d.id] = d; });
    const next = [];
    for (let i = 0; i < level.length; i += 30) {
      const parents = level.slice(i, i + 30).map(function (d) { return "'" + d.id + "' in parents"; }).join(' or ');
      const found = await listFiles(token, '(' + parents + ") and (mimeType = '" + FOLDER + "' or mimeType contains 'video/' or mimeType = '" + GDOC + "' or name contains '대본' or name contains '원고')");
      found.forEach(function (f) {
        const parent = byId[(f.parents || []).filter(function (p) { return byId[p]; })[0]];
        if (!parent) return;
        const item = slim(f, parent.path);
        if (item.mime !== FOLDER) { files.push(item); return; }
        if (SKIP.test(item.name)) return;
        dirs.push(item);
        next.push({ id: item.id, path: parent.path.concat([{ id: item.id, name: item.name }]) });
      });
    }
    level = next;
  }
  return { dirs: dirs, files: files };
}

/* ── 주제 비교: 두 글자씩 잘라 견주고, 흔한 말은 약하게 본다 (라이브 아티팩트와 같은 방식) ── */
function grams(s) {
  const out = new Set();
  String(s).normalize('NFC').toLowerCase().replace(/\.(mp4|mov|mp42)/g, ' ')
    .replace(/의 사본|사본|편집중|편집완료|원고최종|피드백완료|재업로드완료|업로드완?|업완|완료|최종|편집본|수정본|대표님?|대본/g, ' ')
    .split(/[^가-힣a-z0-9]+/).forEach(function (w) {
      for (let i = 0; i < w.length - 1; i += 1) if (!/^\d+$/.test(w.slice(i, i + 2))) out.add(w.slice(i, i + 2));
    });
  return out;
}
const COMMON = grams('영양제 추천 비추천 제품 습관 방법 특징 이유 음식 운동 비교 정리 티어표 좋은 나쁜 필수 별로 효과 종류 선택 기준 주의할 위험한 사람 루틴 하는 있는 없는');
function cover(a, b) {
  const B = grams(b);
  let all = 0;
  let hit = 0;
  grams(a).forEach(function (g) {
    const w = COMMON.has(g) ? 0.25 : 1;
    all += w;
    if (B.has(g)) hit += w;
  });
  return all ? hit / all : 0;
}
function related(a, b) {
  const A = Array.from(grams(a));
  const B = grams(b);
  const rare = A.filter(function (g) { return !COMMON.has(g); });
  return (rare.length ? rare : A).some(function (g) { return B.has(g); });
}
function leadNo(name) { return /^(00|99)/.test(name) ? 0 : Number((/^\D{0,3}0*(\d+)/.exec(name) || [])[1] || 0); }
/* 테스트 릴스 폴더: 00으로 시작하고 최종 영상 모음(00최종영상 등)이 아닌 것 */
function isTestDir(name) { return /^\D{0,3}00(?!\d)/.test(name) && !/최종/.test(name); }
/* 폴더 이름 앞의 릴스 번호. 테스트는 0, 번호가 없으면 null */
function dirNo(name) { return isTestDir(name) ? 0 : leadNo(name) || null; }
function fileNo(name) { return Number((/(?:^|[^\d])0*(\d{1,2})\s*_?\s*(?=[가-힣a-z])/i.exec(name.replace(/^\d{6}_/, '')) || [])[1] || 0); }
const noDigits = function (s) { return s.replace(/\.(mp4|mov|mp42)/gi, ' ').replace(/\d+/g, ' '); };

const CAMERA = /^(IMG|VID|MVI|DSC|DJI|GX|GH|PXL|C\d{4}|Video_\d|\d{8}_\d{6})/i;
const CUT = /최종|편집|가편|완성|수정|자막|대제목|백업|검수|피드백|컷\s*모음|저화질|final|edit|(^|[_\s(])v\d+|\d+차|^\d{1,2}\s*_?\s*[가-힣]|^\d{6}_/i;
const FINAL_DIR = /(^|[\d_\s])최종(\s*(영상|본))?$/;
/* 릴스 폴더 안 영상이 촬영본인지 편집본인지 최종 영상인지 */
function kindOf(file, dirs) {
  if (/ScreenRecording|화면\s*(녹화|기록)/i.test(file.name)) return '';
  if (dirs.some(function (p) { return FINAL_DIR.test(p.name); })) return 'final';
  if (dirs.some(function (p) { return /편집/.test(p.name); })) return 'edit';
  if (dirs.some(function (p) { return /촬영|원본/.test(p.name); }) || CAMERA.test(file.name) || /촬영본|원본/.test(file.name)) return 'shoot';
  return CUT.test(file.name) ? 'edit' : 'shoot';
}
function newest(a, b) { return a.at === b.at ? a.name.localeCompare(b.name, 'ko', { numeric: true }) : (a.at < b.at ? 1 : -1); }

/**
 * 릴스마다 드라이브 단서를 짝짓는다.
 * sure=true  : 노션에 저장된 폴더(folderId)이거나, 번호와 주제가 맞는 릴스 폴더에서 찾음
 * sure=false : 사람이 먼저 열어 봐야 하는 후보 (why에 이유)
 * others     : 여러 대표님이 함께 쓰는 폴더일 때 다른 대표님 이름. 번호 체계가 달라 주제로만 찾고 모두 후보로 둔다
 */
function matchReels(tree, reels, others) {
  const tops = tree.dirs.filter(function (d) { return !d.path.length; });
  const numbered = tops.filter(function (d) { return leadNo(d.name); });
  const taken = {};
  const pick = {};
  function mine(f) {
    const text = f.path.slice(1).map(function (p) { return p.name; }).join(' ') + ' ' + f.name;
    return !others || !others.some(function (n) { return text.indexOf(n) >= 0; });
  }
  // 노션에 저장해 둔 폴더가 있으면 이름이나 번호가 바뀌어도 그 폴더로 본다
  reels.forEach(function (r) {
    const own = r.folderId && tops.filter(function (d) { return d.id === r.folderId; })[0];
    if (!own) return;
    pick[r.key] = { dir: own, sure: true, why: '' };
    taken[own.id] = true;
  });
  if (!others) reels.forEach(function (r) {
    if (pick[r.key]) return;
    const same = numbered.filter(function (d) { return !taken[d.id] && r.no && leadNo(d.name) === r.no; })
      .sort(function (a, b) { return cover(r.topic, b.name) - cover(r.topic, a.name); })[0];
    if (!same || (r.topic && !related(r.topic, same.name))) return;
    pick[r.key] = { dir: same, sure: !!r.topic, why: r.topic ? '' : '주제가 비어 있어 번호만 보고 찾았어요.' };
    taken[same.id] = true;
  });
  // 테스트 릴스는 번호가 모두 00이라 주제가 맞는 00 폴더를 찾는다
  if (!others) reels.forEach(function (r) {
    if (pick[r.key] || !r.test || !r.topic) return;
    const own = tops.filter(function (d) { return !taken[d.id] && isTestDir(d.name) && related(r.topic, d.name); })
      .sort(function (a, b) { return cover(r.topic, b.name) - cover(r.topic, a.name); })[0];
    if (!own) return;
    pick[r.key] = { dir: own, sure: true, why: '' };
    taken[own.id] = true;
  });
  reels.forEach(function (r) {
    if (pick[r.key] || !r.topic) return;
    const best = numbered.filter(function (d) { return !taken[d.id]; })
      .map(function (d) { return { d: d, s: Math.max(cover(r.topic, d.name), cover(d.name, r.topic) * 0.95) }; })
      .sort(function (a, b) { return b.s - a.s; });
    if (!best[0] || best[0].s < (others ? 0.6 : 0.45) || (best[1] && best[1].s >= best[0].s * 0.7)) return;
    pick[r.key] = { dir: best[0].d, sure: false, why: others ? '함께 쓰는 폴더에서 주제로 찾았어요.' : '번호가 달라 주제로 찾은 폴더예요.' };
    taken[best[0].d.id] = true;
  });

  return reels.map(function (r) {
    const p = pick[r.key];
    const out = { ids: r.ids, folder: null, editing: false, done: false, script: null, shoot: null, edit: null, final: null };
    function put(k, files, sure, why) {
      if (!files.length) return;
      out[k] = { sure: sure, why: why || '', files: files.map(function (f) { return { id: f.id, sig: f.sig, name: f.name, url: f.url, at: f.at }; }) };
    }
    if (p) {
      const inside = tree.files.filter(function (f) { return f.path[0] && f.path[0].id === p.dir.id && mine(f); });
      const vids = { shoot: [], edit: [], final: [] };
      inside.filter(function (f) { return /^video\//.test(f.mime); }).forEach(function (f) {
        const k = kindOf(f, f.path.slice(1));
        if (k) vids[k].push(f);
      });
      let docs = inside.filter(function (f) { return !/^(video|image|audio)\//.test(f.mime) && /대본|원고/.test(f.name) && !/레퍼런스/.test(f.name); });
      if (docs.some(function (f) { return /최종/.test(f.name); })) docs = docs.filter(function (f) { return /최종/.test(f.name); });
      out.folder = { name: p.dir.name, url: p.dir.url };
      out.editing = /편집\s*중/.test(p.dir.name);
      out.done = /업완|업로드\s*완료|[_-]\s*완료?$/.test(p.dir.name);
      out.maybe = !p.sure;
      put('script', docs.sort(newest), p.sure, p.why);
      put('shoot', vids.shoot.sort(newest), p.sure, p.why);
      put('edit', vids.edit.sort(newest), p.sure, p.why);
      put('final', vids.final.sort(newest), p.sure, p.why);
    }
    // 릴스 폴더 밖 최종 영상 폴더(00최종영상 등)에서 번호와 주제가 모두 맞는 영상
    if (r.topic && !others && !out.final) {
      put('final', tree.files.filter(function (f) {
        return /^video\//.test(f.mime) && f.path.some(function (y) { return FINAL_DIR.test(y.name); }) &&
          (!p || f.path[0].id !== p.dir.id) && ((fileNo(f.name) && [r.no, r.was].indexOf(fileNo(f.name)) >= 0) || (r.test && /^00(?!\d)/.test(f.name))) && related(r.topic, f.name);
      }).sort(newest), true);
    }
    // 공유·업로드 폴더에 따로 올린 촬영본은 주제로 찾아 후보로만 둔다
    if (r.topic && !others && !out.shoot) {
      put('shoot', tree.files.filter(function (f) {
        return /^video\//.test(f.mime) && f.path[0] && /공유|업로드\s*폴더/.test(f.path[0].name) &&
          !f.path.some(function (y) { return FINAL_DIR.test(y.name); }) && !CAMERA.test(f.name) && !CUT.test(f.name) &&
          related(f.name, r.topic) && cover(noDigits(f.name), r.topic) >= 0.3;
      }).sort(newest), false, '공유 폴더에서 주제로 찾은 영상이에요.');
    }
    return out;
  }).filter(function (o) { return o.folder || o.shoot || o.final; });
}

/* 직함·직업·앞 번호를 뺀 이름: 24홍길동대표님_약사 → 홍길동 */
function bareName(s) {
  return String(s).normalize('NFC').replace(/\([^)]*\)/g, '').replace(/^\d+[_\s]*/, '').replace(/\s*대표님.*$/, '').replace(/[\s_]/g, '');
}
async function clientsRoot(token) {
  let root = String(process.env.DRIVE_CLIENTS_FOLDER_ID || '').trim();
  if (!root) {
    const hit = await listFiles(token, "mimeType = '" + FOLDER + "' and name = '" + CLIENTS_FOLDER_NAME + "'");
    root = hit[0] ? hit[0].id : '';
  }
  if (!root) throw Object.assign(new Error('드라이브에서 ‘' + CLIENTS_FOLDER_NAME + '’ 폴더를 찾지 못했어요. 폴더 공유를 확인해 주세요.'), { status: 502 });
  if (!/^[\w-]+$/.test(root)) throw Object.assign(new Error('드라이브 폴더 ID 형식이 올바르지 않아요.'), { status: 502 });
  return root;
}
/* 연결 확인용: 이 폴더에 새 폴더를 만들 수 있는지 */
async function canAddFolder(token) {
  const resp = await fetch('https://www.googleapis.com/drive/v3/files/' + await clientsRoot(token) + '?supportsAllDrives=true&fields=capabilities(canAddChildren)', { headers: { Authorization: 'Bearer ' + token } });
  const j = await resp.json().catch(function () { return {}; });
  return !!(resp.ok && j.capabilities && j.capabilities.canAddChildren);
}
async function clientFolders(token) {
  const root = await clientsRoot(token);
  const dirs = await listFiles(token, "'" + root + "' in parents and mimeType = '" + FOLDER + "'");
  return dirs.map(function (d) { return slim(d, []); });
}
/* 05_약사대표님들_홍길동김철수이영희 → [홍길동, 김철수, 이영희] */
function sharedNames(folderName) {
  const m = /대표님들(.*)$/.exec(folderName);
  return m ? m[1].replace(/[^가-힣]/g, '').match(/.{3}/g) || [] : null;
}

function folderIdOf(url) { return (/\/folders\/([\w-]+)/.exec(String(url || '')) || [])[1] || ''; }

/* 새 폴더 1개. 같은 번호 폴더가 있는지는 부르는 쪽에서 먼저 확인한다 */
async function createFolder(token, parentId, name) {
  const resp = await fetch('https://www.googleapis.com/drive/v3/files?supportsAllDrives=true&fields=id,name,webViewLink', {
    method: 'POST',
    headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: name, mimeType: FOLDER, parents: [parentId] }),
  });
  const j = await resp.json().catch(function () { return {}; });
  if (resp.ok && j.id) return slim(j, []);
  throw Object.assign(new Error(resp.status === 403 || resp.status === 404
    ? '드라이브에 폴더를 만들 권한이 없어요. ‘' + CLIENTS_FOLDER_NAME + '’ 폴더를 연결 계정에 ‘편집자’로 공유해 주세요.'
    : '드라이브 폴더를 만들지 못했어요 (HTTP ' + resp.status + ').'), { status: 502 });
}
/* 폴더 이름만 바꾼다. 릴스 번호를 맞출 때만 쓴다 */
async function renameFolder(token, id, name) {
  const resp = await fetch('https://www.googleapis.com/drive/v3/files/' + id + '?supportsAllDrives=true&fields=id,name', {
    method: 'PATCH',
    headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: name }),
  });
  if (resp.ok) return;
  throw Object.assign(new Error(resp.status === 403 || resp.status === 404
    ? '드라이브 폴더 이름을 바꿀 권한이 없어요. ‘' + CLIENTS_FOLDER_NAME + '’ 폴더를 연결 계정에 ‘편집자’로 공유해 주세요.'
    : '드라이브 폴더 번호를 바꾸지 못했어요 (HTTP ' + resp.status + ').'), { status: 502 });
}
/* 여러 대표님이 함께 쓰는 폴더인지. 이름을 읽지 못하면 함께 쓰는 폴더로 보고 건드리지 않는다 */
async function isShared(token, id) {
  const resp = await fetch('https://www.googleapis.com/drive/v3/files/' + id + '?supportsAllDrives=true&fields=name', { headers: { Authorization: 'Bearer ' + token } });
  const j = await resp.json().catch(function () { return {}; });
  return !resp.ok || !j.name || !!sharedNames(String(j.name).normalize('NFC'));
}
async function childFolders(token, parentId) {
  return (await listFiles(token, "'" + parentId + "' in parents and mimeType = '" + FOLDER + "'")).map(function (d) { return slim(d, []); });
}
/* 대표님 개인 폴더. 이름으로 찾고, 없으면 노션 클라이언트 DB에 적힌 폴더를 쓴다 */
function ownFolder(folders, name, savedUrl) {
  const saved = folderIdOf(savedUrl);
  return folders.filter(function (d) { return !sharedNames(d.name) && bareName(d.name) === name; })[0] || (saved ? { id: saved } : null);
}
/* 새 릴스 폴더를 만들 대표님 개인 폴더. 여러 대표님이 함께 쓰는 폴더에는 만들지 않는다 */
async function ownFolderId(token, savedUrl, name) {
  const own = ownFolder(await clientFolders(token), name, savedUrl);
  return own ? own.id : '';
}

/* 대표님 한 분: 개별 폴더를 먼저 보고, 없는 릴스만 함께 쓰는 폴더에서 후보를 찾는다 */
async function findForClient(token, folders, name, reels, treeOf, savedUrl) {
  const own = ownFolder(folders, name, savedUrl);
  const shared = folders.filter(function (d) { return (sharedNames(d.name) || []).indexOf(name) >= 0; })[0];
  let out = own ? matchReels(await treeOf(own.id), reels) : [];
  const got = {};
  out.forEach(function (o) { got[o.ids[0]] = true; });
  const rest = reels.filter(function (r) { return !got[r.ids[0]] && !r.done; });
  if (shared && rest.length) {
    out = out.concat(matchReels(await treeOf(shared.id), rest, sharedNames(shared.name).filter(function (n) { return n !== name; })));
  }
  return own || shared ? out : null;
}

module.exports = {
  driveConfig: driveConfig, accessToken: accessToken, readTree: readTree, matchReels: matchReels,
  WRITE_SCOPE: WRITE_SCOPE, createFolder: createFolder, renameFolder: renameFolder, dirNo: dirNo, isShared: isShared, related: related, cover: cover, childFolders: childFolders, ownFolderId: ownFolderId, folderIdOf: folderIdOf, leadNo: leadNo,
  canAddFolder: canAddFolder, clientFolders: clientFolders, findForClient: findForClient, bareName: bareName,
};
