'use strict';

/**
 * POST /api/extend — 연장 확인 뒤 다음 회차 등록
 * 시간 제한과 부분 실패 때문에 한 요청이 한 가지만 한다. 모두 다시 불러도 두 번 만들지 않는다.
 * - do=reels    : 업무DB에 상위 릴스 N행 + 단계별 하위 4행씩 생성
 * - do=calendar : 그 회차의 원고·촬영·업로드 날짜를 구글 캘린더에 맞춤(등록하거나, 날짜가 바뀌었으면 옮김)
 * - do=folders  : 대표님 드라이브 폴더 안에 릴스 번호별 폴더를 만들고 상위 릴스 `결과 링크`에 저장
 * - do=skip     : 연장하지 않기로 한 기록을 남겨 알림을 끈다
 * - do=settle·insight : 그 회차의 정산·인사이트를 끝냈다는 기록을 남겨 알림을 끈다
 * - do=notshoot : 직접 적은 캘린더 일정이 릴스 촬영이 아니라는 기록을 남겨 다시 묻지 않는다
 * 일정 생성 키: round:{대표님 행 ID}:{회차 시작일}:{순서}:{parent|단계}
 */

const N = require('./_notion');
const D = require('./_drive');
const C = require('./_calendar');
const Y = require('./_sync');

const P = N.P;
function bare(id) { return String(id || '').replace(/-/g, '').toLowerCase(); }
function p2(n) { return String(n).padStart(2, '0'); }
function bad(message, status) { return Object.assign(new Error(message), { user: true, status: status || 400 }); }
function keyOf(page) { return N.plainRichText(page.properties[P.taskGenKey]); }
function reelNo(page) { return Number((/^릴스\s*_?\s*(\d+)/.exec(N.pageTitle(page)) || [])[1] || 0); }
function numberOf(page, prop) { const v = page.properties[prop]; return v && typeof v.number === 'number' ? v.number : 0; }
function day(v, name, optional) {
  const s = String(v == null ? '' : v).trim();
  if (!s && optional) return '';
  if (!N.parseYmd(s)) throw bad(name + '을 다시 골라 주세요.');
  return s;
}
function days(a, b) { return Math.round((N.parseYmd(b) - N.parseYmd(a)) / 86400000); }

/* 이 앱이 관리하는 대표님인지 확인한다 */
async function loadClient(id) {
  if (!/^[0-9a-f]{32}$/.test(bare(id))) throw bad('대표님 정보를 찾지 못했어요.');
  const page = await N.getPage(id);
  if (!page || page.archived || page.in_trash || !N.hasMarker(page, P.clientSummary)) throw bad('이 앱에서 관리하는 대표님이 아니에요.', 403);
  return { id: page.id, name: D.bareName(N.pageTitle(page)), folderUrl: N.folderUrl(page.properties[P.clientFolder]) };
}
function prefixOf(client, start) { return 'round:' + bare(client.id) + ':' + start + ':'; }
async function roundRows(prefix) {
  const rows = await N.queryPages('task', { property: P.taskGenKey, rich_text: { starts_with: prefix } });
  return rows.filter(function (p) { return keyOf(p).indexOf(prefix) === 0 && N.hasMarker(p, P.taskRule); });
}

/* 직전 회차 이름을 이어 간다: 2회차 → 3회차, 12월분 → 1월분. 이미 쓴 이름이면 연도를 붙인다 */
function nextRoundName(last, start, used) {
  const old = last ? N.selectName(last.properties[P.taskRound]) : '';
  const m = /^(.*?)(\d+)회차$/.exec(old);
  const month = Number(start.slice(5, 7)) + '월분';
  const name = m ? m[1] + (Number(m[2]) + 1) + '회차' : month;
  return used[name] ? start.slice(0, 4) + '년 ' + month : name;
}

async function makeReels(client, body) {
  const start = day(body.start, '시작일');
  const end = day(body.end, '종료일');
  const uploads = (Array.isArray(body.uploads) ? body.uploads : []).map(function (d) { return day(d, '업로드일', true); });
  const script = day(body.script, '원고 작성일', true);
  const shoot = day(body.shoot, '촬영일', true);
  const time = String(body.time || '');
  if (time && !/^([01]\d|2[0-3]):[0-5]\d$/.test(time)) throw bad('촬영 시간을 다시 골라 주세요.');
  if (uploads.length < 1 || uploads.length > 10) throw bad('편수는 1편부터 10편까지 등록할 수 있어요.');
  if (days(start, end) < 1 || days(start, end) > 62) throw bad('회차 기간을 다시 확인해 주세요.');
  const who = body.who && typeof body.who === 'object' ? body.who : {};
  const people = body.people && typeof body.people === 'object' ? body.people : {};

  const prefix = prefixOf(client, start);
  // 번호가 겹치지 않도록 이 대표님의 상위 릴스를 마커와 상관없이 읽는다(번호·기간만 보고 고치지 않는다)
  function tops(filter) { return N.queryPages('task', { and: [filter, { property: P.taskParent, relation: { is_empty: true } }] }); }
  const got = await Promise.all([tops({ property: P.taskClientLink, relation: { contains: client.id } }), roundRows(prefix)]);
  let all = got[0].filter(reelNo);
  function startOf(p) { return N.dateStart(p.properties[P.taskRoundStart]).slice(0, 10); }
  // 직전 회차의 마지막 릴스. 계약 시작일이 비어 있으면 번호가 가장 큰 릴스를 직전으로 본다
  const last = all.filter(function (p) { return keyOf(p).indexOf(prefix) !== 0 && startOf(p) < start; }).sort(function (a, b) {
    return startOf(a) < startOf(b) ? 1 : (startOf(a) > startOf(b) ? -1 : reelNo(b) - reelNo(a));
  })[0];
  const label = last ? N.selectName(last.properties[P.taskClientName]) : '';
  // 대표님 연결 없이 이름만 적힌 릴스도 번호에 넣는다
  if (label) all = all.concat((await tops({ property: P.taskClientName, select: { equals: label } })).filter(reelNo));

  function endOf(p) { return N.dateStart(p.properties[P.taskRoundEnd]).slice(0, 10) || startOf(p); }
  const taken = all.filter(function (p) { return keyOf(p).indexOf(prefix) !== 0 && startOf(p) && startOf(p) <= end && endOf(p) >= start; });
  if (taken.length) throw bad('이 기간과 겹치는 회차가 노션에 이미 있어요. 새로 만들지 않았어요.', 409);

  const rows = {};
  got[1].forEach(function (p) { rows[keyOf(p).slice(prefix.length)] = p; });
  // 앞선 시도에서 만든 릴스가 있으면 그때 정한 회차 이름을 그대로 쓴다
  const made = Object.keys(rows).filter(function (k) { return /:parent$/.test(k); }).map(function (k) { return rows[k]; });
  const used = {};
  all.forEach(function (p) { if (keyOf(p).indexOf(prefix) !== 0) used[N.selectName(p.properties[P.taskRound])] = true; });
  const round = (made[0] && N.selectName(made[0].properties[P.taskRound])) || nextRoundName(last, start, used);
  const field = last && last.properties[P.taskField] && last.properties[P.taskField].multi_select;
  // 앞선 시도에서 만든 릴스가 있으면 그 번호를 기준으로 이어 붙여, 다시 시도해도 번호가 밀리지 않는다
  function slotOf(p) { return Number(keyOf(p).slice(prefix.length).split(':')[0]) - 1; }
  function firstOf(read, from) {
    if (made[0]) return read(made[0]) - slotOf(made[0]);
    return Math.max.apply(null, [0].concat(from.map(read))) + 1;
  }
  const firstNo = firstOf(reelNo, all);
  const firstOrder = firstOf(function (p) { return numberOf(p, P.taskRoundOrder); }, all.filter(function (p) { return !last || startOf(p) === startOf(last); }));
  const slots = uploads.map(function (d, i) {
    return { slot: p2(i + 1), upload: d, page: rows[p2(i + 1) + ':parent'] || null, no: firstNo + i, order: firstOrder + i };
  });
  const errors = [];
  let created = 0;
  function base(key, stage, name, due, t) {
    const props = {};
    props[P.taskStatus] = N.selectProp('대기');
    props[P.taskClientLink] = N.relationProp([client.id]);
    props[P.taskGenKey] = N.richText(prefix + key);
    props[P.taskRule] = N.richText(N.MARKER + (stage ? ' 단계=' + stage + ' · 담당자=' + name : ' 규칙=연장등록'));
    if (due) props[P.taskDue] = { date: { start: t ? due + 'T' + t + ':00+09:00' : due } };
    return props;
  }
  await N.runWithConcurrency(slots.filter(function (s) { return !s.page; }), 3, async function (s) {
    const props = base(s.slot + ':parent', '', '', s.upload);
    props[P.taskTitle] = N.titleProp('릴스' + p2(s.no) + '_마감');
    props[P.taskRound] = N.selectProp(round);
    props[P.taskRoundOrder] = N.numberProp(s.order);
    props[P.taskRoundStart] = N.dateProp(start);
    props[P.taskRoundEnd] = N.dateProp(end);
    props[P.taskGoal] = N.numberProp(slots.length);
    if (label) props[P.taskClientName] = N.selectProp(label);
    if (field && field.length) props[P.taskField] = { multi_select: field.map(function (o) { return { name: o.name }; }) };
    try { s.page = await N.createPage('task', props); created += 1; } catch (e) { errors.push(e.message); }
  });
  const kids = [];
  slots.forEach(function (s) {
    if (s.page) N.STEPS.forEach(function (st) { if (!rows[s.slot + ':' + st.key]) kids.push({ s: s, st: st }); });
  });
  await N.runWithConcurrency(kids, 3, async function (k) {
    const st = k.st;
    const name = String(who[st.key] || '').replace(/[·|\n]/g, ' ').trim().slice(0, 30) || '미배정';
    const due = { script: script, shoot: shoot, edit: '', upload: k.s.upload }[st.key];
    const props = base(k.s.slot + ':' + st.key, st.stage, name, due, st.key === 'shoot' ? time : '');
    const ids = N.cleanIds(people[st.key]);
    if (ids.length) props[P.taskPeople] = N.peopleProp(ids);
    props[P.taskTitle] = N.titleProp(st.stage);
    props[P.taskParent] = N.relationProp([k.s.page.id]);
    try { await N.createPage('task', props); created += 1; } catch (e) { errors.push(e.message); }
  });
  if (errors.length) {
    throw bad('노션에 일부만 만들었어요. 다시 누르면 남은 것만 이어서 만들어요. (' + errors[0] + ')', 502);
  }
  return { round: round, created: created, reels: slots.map(function (s) { return { id: s.page.id, no: s.no, url: N.pageUrl(s.page) }; }) };
}

/* 방금 만든 행은 노션 검색에 조금 늦게 나올 수 있어 편수가 맞을 때까지 잠깐 기다린다 */
async function loadRound(client, body) {
  const start = day(body.start, '시작일');
  const want = Math.min(10, Math.max(1, Number(body.count) || 1));
  const prefix = prefixOf(client, start);
  for (let i = 0; i < 5; i += 1) {
    const rows = await roundRows(prefix);
    if (rows.length >= want * 5) {
      const reels = {};
      rows.forEach(function (p) {
        const m = /^(\d+):(\w+)$/.exec(keyOf(p).slice(prefix.length));
        if (m) (reels[m[1]] = reels[m[1]] || { slot: m[1] })[m[2]] = p;
      });
      return Object.keys(reels).sort().map(function (k) { return reels[k]; }).filter(function (r) { return r.parent; });
    }
    await new Promise(function (ok) { setTimeout(ok, 1500); });
  }
  throw bad('노션에서 방금 만든 릴스를 아직 다 읽지 못했어요. 잠시 뒤 다시 시도해 주세요.', 502);
}
function google() {
  const cfg = D.driveConfig();
  if (!cfg) throw bad('구글 연결 키가 아직 없어요. 노션 등록은 그대로 두었어요.', 503);
  return cfg;
}

async function makeEvents(client, body) {
  const cfg = google();
  const rows = await loadRound(client, body);
  const prefix = prefixOf(client, body.start);
  const reels = rows.map(function (r) {
    const steps = {};
    ['script', 'shoot', 'upload'].forEach(function (k) { if (r[k]) steps[k] = Y.stepOf(N.mapTaskPage(r[k])); });
    return { slot: r.slot, no: reelNo(r.parent), parent: Y.stepOf(N.mapTaskPage(r.parent)), steps: steps, page: r.parent };
  });
  const token = await D.accessToken(cfg, C.SCOPE);
  // 캘린더에서 먼저 옮겨 둔 날짜가 있으면 노션에 넣고 나서 맞춘다. 순서가 바뀌면 옮긴 날짜가 지워진다
  await Y.pullRound(token, prefix, client.name, reels);
  const out = await C.syncEvents(token, prefix, C.planOf(prefix, client.name, reels));
  if (out.errors.length) throw bad((out.created + out.linked + out.moved ? out.created + out.linked + out.moved + '건은 맞췄어요. ' : '') + out.errors.join(' '), 502);
  await N.runWithConcurrency(reels, 3, async function (r) {
    const rule = N.plainRichText(r.page.properties[P.taskRule]);
    if (/캘린더=등록/.test(rule)) return;
    const patch = {};
    patch[P.taskRule] = N.richText(rule + ' · 캘린더=등록');
    await N.updatePage(r.page.id, patch);
  });
  return { created: out.created, linked: out.linked, moved: out.moved };
}

async function makeFolders(client, body) {
  const cfg = google();
  const reels = await loadRound(client, body);
  const token = await D.accessToken(cfg, D.WRITE_SCOPE);
  const root = await D.ownFolderId(token, client.folderUrl, client.name);
  if (!root) throw bad('드라이브에서 ' + client.name + ' 대표님 폴더를 찾지 못했어요. 노션 클라이언트 DB의 ‘드라이브 폴더’에 주소를 넣어 주세요.', 502);
  const have = await D.childFolders(token, root);
  const out = [];
  for (const r of reels) {
    const no = reelNo(r.parent);
    const link = r.parent.properties[P.taskResult];
    const saved = N.folderUrl(link);
    if (saved) {
      const old = have.filter(function (d) { return d.id === D.folderIdOf(saved); })[0];
      out.push({ id: r.parent.id, no: no, name: old ? old.name : '', url: saved });
      continue;
    }
    if (link && link.url) throw bad('릴스' + p2(no) + '의 ‘결과 링크’에 다른 주소가 있어 바꾸지 않았어요.', 409);
    // 번호가 같은 폴더를 미리 만들어 뒀으면 그 폴더를 잇는다
    const same = have.filter(function (d) { return D.leadNo(d.name) === no; })[0];
    const dir = same || await D.createFolder(token, root, p2(no) + '_주제미정');
    const url = 'https://drive.google.com/drive/folders/' + dir.id;
    const patch = {};
    patch[P.taskResult] = { url: url };
    await N.updatePage(r.parent.id, patch);
    out.push({ id: r.parent.id, no: no, name: dir.name, url: url, existed: !!same });
  }
  return { folders: out };
}

/* 끝난 일 1건을 완료 행으로 남겨 알림을 끈다: 연장 안 함 · 정산 완료 · 인사이트 정리 */
const RECORDS = {
  skip: { key: 'extend', name: '연장 안 함', date: '다음 결제일', rule: '연장안함' },
  settle: { key: 'settle', name: '정산 완료', date: '회차 시작일', rule: '정산완료' },
  insight: { key: 'insight', name: '인사이트 정리 완료', date: '회차 시작일', rule: '인사이트정리' },
};
async function record(client, body) {
  const start = day(body.start, '시작일');
  const x = RECORDS[body.do];
  const key = x.key + ':' + bare(client.id) + ':' + start;
  if ((await roundRows(key)).length) return {};
  const props = {};
  props[P.taskTitle] = N.titleProp(x.name + ' (' + x.date + ' ' + Number(start.slice(5, 7)) + '/' + Number(start.slice(8)) + ')');
  props[P.taskClientLink] = N.relationProp([client.id]);
  props[P.taskStatus] = N.selectProp('완료');
  props[P.taskGenKey] = N.richText(key);
  props[P.taskRule] = N.richText(N.MARKER + ' 규칙=' + x.rule);
  await N.createPage('task', props);
  return {};
}

async function notShoot(client, body) {
  const event = String(body.event || '');
  if (!/^[\w-]{5,200}$/.test(event)) throw bad('캘린더 일정을 찾지 못했어요.');
  const start = day(body.start, '일정 날짜');
  const key = 'event:' + bare(client.id) + ':' + event;
  if ((await roundRows(key)).length) return {};
  const props = {};
  props[P.taskTitle] = N.titleProp('릴스 촬영 아님 (캘린더 ' + Number(start.slice(5, 7)) + '/' + Number(start.slice(8)) + ')');
  props[P.taskClientLink] = N.relationProp([client.id]);
  props[P.taskStatus] = N.selectProp('완료');
  props[P.taskGenKey] = N.richText(key);
  props[P.taskRule] = N.richText(N.MARKER + ' 규칙=캘린더제외');
  await N.createPage('task', props);
  return {};
}

const JOBS = { reels: makeReels, calendar: makeEvents, folders: makeFolders, skip: record, settle: record, insight: record, notshoot: notShoot };

module.exports = async function handler(req, res) {
  if ((req.method || 'GET').toUpperCase() !== 'POST') {
    res.setHeader('Allow', 'POST');
    return N.send(res, 405, { ok: false, error: 'POST 요청만 지원해요.' });
  }
  try {
    const body = N.readJson(req);
    const job = Object.prototype.hasOwnProperty.call(JOBS, body.do) ? JOBS[body.do] : null;
    if (!job) throw bad('어떤 일을 할지 알 수 없는 요청이에요.');
    if (!N.notionConfig().token) return N.send(res, 503, { ok: false, configured: false, error: N.NOT_CONFIGURED_MSG });
    const client = await loadClient(body.client_id);
    return N.send(res, 200, Object.assign({ ok: true }, await job(client, body)));
  } catch (err) {
    if (err && err.user) return N.send(res, err.status, { ok: false, error: err.message });
    const mapped = N.errorPayload(err);
    return N.send(res, mapped.status, mapped.payload);
  }
};
