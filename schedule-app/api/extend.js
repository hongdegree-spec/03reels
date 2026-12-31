'use strict';

/**
 * POST /api/extend — 연장 확인 뒤 다음 회차 등록
 * 시간 제한과 부분 실패 때문에 한 요청이 한 가지만 한다. 모두 다시 불러도 두 번 만들지 않는다.
 * - do=spare    : 새 회차에 넣을 수 있는 기존 릴스 목록(읽기만)
 * - do=reels    : 편마다 고른 기존 릴스(use)를 새 회차에 넣거나, 상위 릴스 1행 + 단계별 하위 4행을 새로 만든다
 * - do=calendar : 그 회차의 원고·촬영·업로드 날짜를 구글 캘린더에 맞춤(등록하거나, 날짜가 바뀌었으면 옮김)
 *                  shoots=[{ id, event }]: 사람이 방금 촬영일을 직접 저장한 촬영. 이것만 완료됐거나 지난 날짜여도 일정을 만들거나 고른 일정(event)과 잇는다
 * - do=shoots   : `약속` 캘린더에 이 대표님 이름으로 적힌 촬영 일정 목록(읽기만). 최근 8주 ~ 앞으로 60일
 * - do=folders  : 이미 있는 릴스 폴더의 번호를 노션 번호에 맞추고, 원고가 끝난 릴스는 폴더를 만들어 상위 릴스 `결과 링크`에 저장
 * - do=skip     : 연장하지 않기로 한 기록을 남겨 알림을 끈다
 * - do=settle·insight : 그 회차의 정산·인사이트를 끝냈다는 기록을 남겨 알림을 끈다
 * - do=unpaid   : 정산을 받기 전에 시작한 회차라는 기록(대기)을 남긴다. settle이 이 행을 완료로 바꾼다
 * - do=bill     : 회차의 정산 여부(paid)와 금액(amount)을 저장한다
 * - do=period   : 회차의 시작일(from)과 종료일(to)을 바꾼다. 원고·촬영·업로드 날짜는 그대로 둔다
 * - do=price    : 대표님의 회차당 정산 금액을 저장한다
 * - do=stop·resume : 회차를 중지하거나 다시 시작한다. 릴스는 그대로 두고 앞으로의 캘린더 일정만 취소하거나 되살린다
 * - do=remove   : 회차를 지운다. keep이면 릴스는 남겨 다음 회차에 쓸 수 있게 하고, 아니면 노션 휴지통으로 옮긴다
 * - do=notshoot : 직접 적은 캘린더 일정이 릴스 촬영이 아니라는 기록을 남겨 다시 묻지 않는다
 * 일정 생성 키: round:{대표님 행 ID}:{회차 시작일}:{순서}:{parent|단계}
 */

const N = require('./_notion');
const L = require('./_label');
const R = require('./_rename');
const D = require('./_drive');
const C = require('./_calendar');
const Y = require('./_sync');
const S = require('./_samples');
const F = require('./_folder');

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
  return { id: page.id, status: N.selectName(page.properties[P.clientCheckStatus]), title: N.pageTitle(page), name: D.bareName(N.pageTitle(page)), folderUrl: N.folderUrl(page.properties[P.clientFolder]), price: N.priceOf(page), field: N.mapClientPage(page).sample_field, renaming: !!N.mapClientPage(page).renaming };
}
function prefixOf(client, start) { return 'round:' + bare(client.id) + ':' + start + ':'; }
async function roundRows(prefix) {
  const rows = await N.queryPages('task', { property: P.taskGenKey, rich_text: { starts_with: prefix } });
  return rows.filter(function (p) { return keyOf(p).indexOf(prefix) === 0 && N.hasMarker(p, P.taskRule); });
}

/* 직전 회차 이름을 이어 간다: 2회차 → 3회차, 12월분 → 1월분. 이미 쓴 이름이면 연도를 붙인다 */
function isTest(p) { return /테스트/.test(N.selectName(p.properties[P.taskRound])); }
/* 이 정식 회차에 함께 보일 테스트 회차의 릴스. 앞선 정식 회차가 없거나, 그 뒤에 진행한 테스트만 해당한다(2026-12-31 사용자 결정) */
function testsBefore(client, all, start) {
  const own = all.filter(function (p) { return startOf(p) && N.hasMarker(p, P.taskRule) && N.relationIds(p.properties[P.taskClientLink]).some(function (id) { return bare(id) === bare(client.id); }); });
  const prev = own.filter(function (p) { return !isTest(p) && startOf(p) < start; }).map(startOf).sort().pop() || '';
  return own.filter(function (p) { return isTest(p) && startOf(p) > prev && startOf(p) <= start; });
}
function nextRoundName(last, start, used, test) {
  // 테스트 회차를 여러 번 만들어도 이름이 겹치면 한 회차로 합쳐지므로 번호를 붙인다
  if (test) {
    let n = 1;
    while (used[n > 1 ? '테스트 ' + n : '테스트']) n += 1;
    return n > 1 ? '테스트 ' + n : '테스트';
  }
  const old = last ? N.selectName(last.properties[P.taskRound]) : '';
  const m = /^(.*?)(\d+)회차$/.exec(old);
  const month = Number(start.slice(5, 7)) + '월분';
  const name = m ? m[1] + (Number(m[2]) + 1) + '회차' : month;
  return used[name] ? start.slice(0, 4) + '년 ' + month : name;
}

/* 이 대표님의 상위 릴스 전부와 직전 회차. 대표님 연결 없이 이름만 적힌 릴스도 읽는다(번호·기간만 보고 고치지 않는다) */
function startOf(p) { return N.dateStart(p.properties[P.taskRoundStart]).slice(0, 10); }
function endOf(p) { return N.dateStart(p.properties[P.taskRoundEnd]).slice(0, 10) || startOf(p); }
async function loadTops(client, start, tag, loose) {
  function tops(filter) { return N.queryPages('task', { and: [filter, { property: P.taskParent, relation: { is_empty: true } }] }); }
  const prefix = prefixOf(client, start);
  // loose: 아직 회차가 없으면 제목에 번호가 없는 페이지도 읽는다(2027-01-01 사용자 결정). 앱이 남긴 기록과 단건 할 일은 생성 키나 표시가 있어 빠진다
  function fits(p) { return N.isReel(p) || (loose && !keyOf(p) && !N.hasMarker(p, P.taskRule) && !startOf(p) && !N.selectName(p.properties[P.taskRound])); }
  let all = (await tops({ property: P.taskClientLink, relation: { contains: client.id } })).filter(fits);
  // 직전 회차의 마지막 릴스. 계약 시작일이 비어 있으면 번호가 가장 큰 릴스를 직전으로 본다
  const last = all.filter(function (p) { return keyOf(p).indexOf(prefix) !== 0 && startOf(p) < start; }).sort(function (a, b) {
    return startOf(a) < startOf(b) ? 1 : (startOf(a) > startOf(b) ? -1 : reelNo(b) - reelNo(a));
  })[0];
  // 테스트 회차에 넣은 샘플 릴스의 `클라이언트` 칸에는 분야 이름이 적혀 있다. 그 이름으로 찾으면 다른 대표님의 샘플까지 섞이므로 보지 않는다
  const label = last && (!S.fieldOf(last) || S.tagBefore(last)) ? N.selectName(last.properties[P.taskClientName]) : '';
  // tag: 업무DB `클라이언트` 칸에 적는 이 대표님 이름. 연결 없이 태그만 있는 릴스도 이 대표님 것으로 본다(2026-12-31 사용자 결정)
  for (const name of [label, tag].filter(function (n, i, list) { return n && list.indexOf(n) === i; })) {
    const have = {};
    all.forEach(function (p) { have[bare(p.id)] = true; });
    all = all.concat((await tops({ property: P.taskClientName, select: { equals: name } })).filter(function (p) {
      return fits(p) && !have[bare(p.id)] && (name === label || !S.fieldOf(p));
    }));
  }
  return { all: all, last: last, label: label };
}
/**
 * 상위 릴스를 새 회차에 넣을 수 없는 까닭. 넣을 수 있으면 ''
 * 완료되지 않았고, 어느 회차에도 묶이지 않았고, 이 대표님 것만 쓸 수 있다. 진행 중이어도 된다(2026-12-31 사용자 결정)
 */
function whyNot(p, client) {
  const status = N.selectName(p.properties[P.taskStatus]) || '대기';
  const round = N.selectName(p.properties[P.taskRound]);
  const owners = N.relationIds(p.properties[P.taskClientLink]);
  if (startOf(p) || endOf(p) || round) return (round || Number((startOf(p) || endOf(p)).slice(5, 7)) + '월분') + '에 묶여 있어요';
  if (status === '완료') return '이미 완료했어요';
  if (keyOf(p)) return '다른 일정에서 만든 릴스예요';
  if (owners.some(function (id) { return bare(id) !== bare(client.id); })) return '다른 대표님과 연결돼 있어요';
  return '';
}
/**
 * 릴스 번호(2027-01-01 사용자 결정): 회차가 진행되는 순서대로 이어서 매긴다.
 * 테스트 회차의 릴스는 모두 00이고 세지 않아, 정식 회차는 01부터 이어진다.
 * 회차에 묶였거나 끝난 릴스의 가장 큰 번호를 돌려준다. 아직 고를 수 있는 릴스는 회차에 넣을 때 다시 매기므로 세지 않는다
 */
function lastNo(client, all, prefix) {
  return Math.max.apply(null, [0].concat(all.filter(function (p) {
    const owners = N.relationIds(p.properties[P.taskClientLink]);
    return !isTest(p) && keyOf(p).indexOf(prefix) !== 0 && whyNot(p, client) && (!owners.length || owners.some(function (id) { return bare(id) === bare(client.id); }));
  }).map(reelNo)));
}
/* 제목의 숫자만 바꾼다. 번호가 없던 제목은 앞에 번호를 붙이고 원래 내용을 남긴다 */
function renumber(title, no) {
  const text = String(title || '').trim();
  if (/^릴스\s*_?\s*\d+/.test(text)) return text.replace(/^(릴스\s*_?\s*)\d+/, '$1' + p2(no));
  return '릴스' + p2(no) + '_' + (text.replace(/^릴스(\s*_\s*|\s+|$)/, '') || '마감');
}
async function kidsOf(ids) {
  const out = {};
  for (let i = 0; i < ids.length; i += 50) {
    const rows = await N.queryPages('task', { or: ids.slice(i, i + 50).map(function (id) { return { property: P.taskParent, relation: { contains: id } }; }) });
    rows.forEach(function (k) {
      const top = bare(N.relationIds(k.properties[P.taskParent])[0]);
      (out[top] = out[top] || []).push(k);
    });
  }
  return out;
}
/* 샘플 추천 순서: 원고 완료 → 원고 쓰는 중 → 주제만 있음 → 주제도 없음 */
function rankOf(x) { return x.script === '완료' ? 0 : x.script !== '대기' ? 1 : x.topic ? 2 : 3; }
/* 새 회차에 넣을 수 있는 기존 릴스와, 회차는 없지만 쓸 수 없는 릴스(까닭과 함께). 읽기만 한다 */
async function spare(client, body) {
  const tag = await L.clientLabel(client.title, client.id);
  const got = await loadTops(client, day(body.start, '시작일'), tag.fresh ? '' : tag.name, true);
  const free = got.all.map(function (p) { return { page: p, why: whyNot(p, client) }; })
    .filter(function (x) { return !x.why || !(startOf(x.page) || endOf(x.page) || N.selectName(x.page.properties[P.taskRound])); })
    .filter(function (x) { return N.selectName(x.page.properties[P.taskStatus]) !== '완료'; })
    // 번호가 없는 페이지는 번호가 있는 릴스 뒤에 둔다
    .sort(function (a, b) { return (N.isReel(b.page) ? 1 : 0) - (N.isReel(a.page) ? 1 : 0) || reelNo(a.page) - reelNo(b.page); });
  // 분야별 남은 샘플. 숨긴 분야와 다른 대표님이 쓰는 샘플은 뺀다
  const more = await Promise.all([S.tops(), S.hiddenRows()]);
  const off = more[1].map(function (p) { return S.keyOf(p).slice(S.HIDE.length); });
  const pool = more[0].filter(function (p) { return !S.whyNot(p) && off.indexOf(S.fieldOf(p)) < 0; });
  const kids = await kidsOf(free.filter(function (x) { return !x.why; }).map(function (x) { return x.page.id; }).concat(pool.map(function (p) { return p.id; })));
  const samples = pool.map(function (p) {
    const x = info({ page: p, why: '' });
    const s = (kids[bare(p.id)] || []).map(function (k) { return N.mapTaskPage(k); }).filter(function (t) { return t.step === 'script'; })[0];
    x.field = S.fieldOf(p);
    x.script = s ? s.status : '대기';
    return x;
  }).sort(function (a, b) { return rankOf(a) - rankOf(b) || a.no - b.no; });
  // 먼저 고를 분야: 이 대표님이 마지막으로 쓴 분야 → 등록할 때 고른 분야
  const lastSample = got.all.filter(S.fieldOf).sort(function (a, b) { return startOf(a) < startOf(b) ? 1 : -1; })[0];
  function info(x) {
    const list = (kids[bare(x.page.id)] || []).map(function (k) { return N.mapTaskPage(k); });
    const done = list.filter(function (t) { return t.status !== '대기'; });
    const up = list.filter(function (t) { return t.step === 'upload'; })[0];
    return { id: x.page.id, upload: ((up && up.due) || N.dateStart(x.page.properties[P.taskDue])).slice(0, 10), no: reelNo(x.page), numbered: N.isReel(x.page), title: N.pageTitle(x.page), topic: N.plainRichText(x.page.properties[P.taskTopic]), why: x.why, steps: done.map(function (t) { return t.stage + ' ' + t.status; }) };
  }
  return {
    next: lastNo(client, got.all, prefixOf(client, body.start)) + 1,
    reels: free.filter(function (x) { return !x.why; }).map(info),
    locked: free.filter(function (x) { return x.why && N.isReel(x.page); }).map(info),
    samples: samples,
    field: (lastSample && S.fieldOf(lastSample)) || client.field || '',
  };
}

async function makeReels(client, body) {
  // 편수가 많으면 한 번에 다 만들 수 없다. 시간이 다 되면 { more, seen }을 돌려주고, 화면이 이어서 부른다
  const until = Date.now() + 30000;
  let left = 0;
  function late() { if (Date.now() < until) return false; left += 1; return true; }
  const start = day(body.start, '시작일');
  const end = day(body.end, '종료일');
  const uploads = (Array.isArray(body.uploads) ? body.uploads : []).map(function (d) { return day(d, '업로드일', true); });
  const script = day(body.script, '원고 작성일', true);
  const shoot = day(body.shoot, '촬영일', true);
  const time = String(body.time || '');
  if (time && !/^([01]\d|2[0-3]):[0-5]\d$/.test(time)) throw bad('촬영 시간을 다시 골라 주세요.');
  // 회차 안의 자리 번호가 두 자리라 99편까지 넣을 수 있다
  if (uploads.length < 1 || uploads.length > 99) throw bad('편수를 다시 확인해 주세요.');
  if (days(start, end) < 1 || days(start, end) > 62) throw bad('회차 기간을 다시 확인해 주세요.');
  const who = body.who && typeof body.who === 'object' ? body.who : {};
  const people = body.people && typeof body.people === 'object' ? body.people : {};
  // 편마다 쓸 기존 릴스. 비어 있으면 새로 만든다
  const use = uploads.map(function (d, i) { return bare(Array.isArray(body.use) ? body.use[i] : ''); });
  if (use.some(function (id, i) { return id && use.indexOf(id) !== i; })) throw bad('같은 릴스를 두 번 골랐어요.');

  const prefix = prefixOf(client, start);
  const label = await L.clientLabel(client.title, client.id);
  const got = await Promise.all([loadTops(client, start, label.fresh ? '' : label.name, true), roundRows(prefix)]);
  // 앞에서 만든 줄이 노션 검색에 아직 다 안 나왔으면 기다린다. 모르고 이어서 만들면 같은 릴스가 겹친다
  const seen = Number(body.seen) || 0;
  for (let i = 0; i < 8 && got[1].length < seen; i += 1) {
    await new Promise(function (ok) { setTimeout(ok, 1500); });
    got[1] = await roundRows(prefix);
    if (got[1].length >= seen) got[0] = await loadTops(client, start, label.fresh ? '' : label.name, true);
  }
  if (got[1].length < seen) throw bad('노션에서 방금 만든 릴스를 아직 다 읽지 못했어요. 잠시 뒤 다시 시도해 주세요.', 502);
  const known = {};
  got[1].forEach(function (p) { known[bare(p.id)] = true; });
  const all = got[0].all;
  const last = got[0].last;

  // 테스트 기간이 끝나기 전에도 정식 회차를 시작할 수 있다
  const tests = body.test === true ? [] : testsBefore(client, all, start);
  const taken = all.filter(function (p) { return keyOf(p).indexOf(prefix) !== 0 && startOf(p) && startOf(p) <= end && endOf(p) >= start && (body.test === true || tests.indexOf(p) < 0); });
  if (taken.length) throw bad('이 기간과 겹치는 회차가 노션에 이미 있어요. 새로 만들지 않았어요.', 409);

  const rows = {};
  got[1].forEach(function (p) { rows[keyOf(p).slice(prefix.length)] = p; });
  // 앞선 시도에서 만든 릴스가 있으면 그때 정한 회차 이름을 그대로 쓴다
  const made = Object.keys(rows).filter(function (k) { return /:parent$/.test(k); }).map(function (k) { return rows[k]; });
  const used = {};
  all.forEach(function (p) { if (keyOf(p).indexOf(prefix) !== 0) used[N.selectName(p.properties[P.taskRound])] = true; });
  const round = (made[0] && N.selectName(made[0].properties[P.taskRound])) || nextRoundName(last, start, used, body.test === true);
  const field = last && last.properties[P.taskField] && last.properties[P.taskField].multi_select;
  // 고른 기존 릴스: 창을 연 뒤에 노션에서 바뀌었을 수 있어 저장 직전에 다시 확인한다
  const outside = {};
  for (const id of use) {
    if (id && !all.some(function (x) { return bare(x.id) === id; })) {
      if (!/^[0-9a-f]{32}$/.test(id)) throw bad('고른 릴스를 찾지 못했어요. 창을 닫고 다시 골라 주세요.', 409);
      const p = await N.getPage(id);
      if (p && !p.archived && !p.in_trash && p.properties && p.properties[P.taskSample]) outside[id] = p;
    }
  }
  const picked = use.map(function (id, i) {
    if (!id) return null;
    const p = all.filter(function (x) { return bare(x.id) === id; })[0] || outside[id];
    const mine = p && keyOf(p) === prefix + p2(i + 1) + ':parent';
    const why = p ? (mine ? '' : outside[id] ? S.whyNot(p) : whyNot(p, client)) : '노션에서 찾지 못했어요';
    if (why) throw bad((p ? (N.isReel(p) ? '릴스' + p2(reelNo(p)) : '‘' + N.pageTitle(p) + '’') + ': ' : '고른 릴스를 ') + why + '. 창을 닫고 다시 골라 주세요.', 409);
    const other = rows[p2(i + 1) + ':parent'];
    if (other && bare(other.id) !== id) throw bad('이 회차에 이미 다른 릴스를 넣었어요. 새로고침해서 확인해 주세요.', 409);
    return p;
  });
  // 번호는 앞 회차에 이어 편 순서대로 매긴다. 이 회차의 릴스는 빼고 세므로 다시 시도해도 밀리지 않는다
  const before = lastNo(client, all, prefix);
  function slotOf(p) { return Number(keyOf(p).slice(prefix.length).split(':')[0]) - 1; }
  function firstOf(read, from, seat, sample) {
    if (sample) return read(sample) - seat(slotOf(sample));
    return Math.max.apply(null, [0].concat(from.map(read))) + 1;
  }
  function orderOf(p) { return numberOf(p, P.taskRoundOrder); }
  const firstOrder = firstOf(orderOf, all.filter(function (p) { return last ? startOf(p) === startOf(last) : N.relationIds(p.properties[P.taskClientLink]).length; }), function (i) { return i; }, made[0]);
  // 계약 순번을 릴스 번호와 같게 써 온 대표님은 그대로 따른다
  // 테스트 릴스(00)는 세지 않으므로 마지막 정식 회차만 본다. 정식 회차가 처음이면 번호와 같게 시작한다
  const formal = all.filter(function (p) { return !isTest(p) && startOf(p) && startOf(p) < start; }).sort(function (a, b) { return startOf(a) < startOf(b) ? 1 : startOf(a) > startOf(b) ? -1 : reelNo(b) - reelNo(a); })[0];
  const sameOrder = body.test !== true && (formal ? orderOf(formal) === reelNo(formal) : !!last && !before);
  const slots = uploads.map(function (d, i) {
    const had = rows[p2(i + 1) + ':parent'];
    // 앞선 시도에서 이미 넣은 릴스는 그때 매긴 번호를 그대로 쓴다
    const no = body.test === true ? 0 : (had && reelNo(had)) || before + i + 1;
    return { slot: p2(i + 1), upload: d, page: picked[i] || had || null, old: !!use[i], no: no, order: sameOrder ? no : firstOrder + i };
  });
  const errors = [];
  let created = 0;
  function base(key, stage, name, due, t) {
    const props = {};
    props[P.taskStatus] = N.selectProp('대기');
    props[P.taskClientLink] = N.relationProp([client.id]);
    if (label.name) props[P.taskClientName] = N.selectProp(label.name);
    props[P.taskGenKey] = N.richText(prefix + key);
    props[P.taskRule] = N.richText(stage ? N.withWait(N.MARKER + ' 단계=' + stage + ' · 담당자=' + name, N.todayKst()) : N.MARKER + ' 규칙=연장등록');
    if (due) props[P.taskDue] = { date: { start: t ? due + 'T' + t + ':00+09:00' : due } };
    return props;
  }
  await N.runWithConcurrency(slots.filter(function (s) { return !s.page; }), label.fresh ? 1 : 3, async function (s) {
    if (late()) return;
    const props = base(s.slot + ':parent', '', '', s.upload);
    props[P.taskTitle] = N.titleProp('릴스' + p2(s.no) + '_마감');
    props[P.taskRound] = N.selectProp(round);
    props[P.taskRoundOrder] = N.numberProp(s.order);
    props[P.taskRoundStart] = N.dateProp(start);
    props[P.taskRoundEnd] = N.dateProp(end);
    props[P.taskGoal] = N.numberProp(slots.length);
    if (field && field.length) props[P.taskField] = { multi_select: field.map(function (o) { return { name: o.name }; }) };
    try { s.page = await N.createPage('task', props); known[bare(s.page.id)] = true; created += 1; } catch (e) { errors.push(e.message); }
  });
  const dues = function (s) { return { script: script, shoot: shoot, edit: '', upload: s.upload }; };
  function helper(key) {
    return { name: String(who[key] || '').replace(/[·|\n]/g, ' ').trim().slice(0, 30) || '미배정', ids: N.cleanIds(people[key]) };
  }
  // 기존 릴스는 회차·날짜·표시만 넣는다. 주제와 상태는 그대로 두고, 완료된 단계의 날짜도 바꾸지 않는다
  const olds = slots.filter(function (s) { return s.old; });
  const have = olds.length ? await kidsOf(olds.map(function (s) { return s.page.id; })) : {};
  /* 정식 회차에 넣은 샘플은 이 대표님 릴스가 된다. 원래 적힌 분야 이름은 회차를 지울 때 돌려놓으려고 남긴다 */
  function claim(page, patch) {
    const was = S.tagOf(page);
    if (body.test === true || !label.name || !was || was === label.name) return;
    patch[P.taskClientName] = N.selectProp(label.name);
    if (!S.tagBefore(page)) patch[P.taskRule] = N.richText(((patch[P.taskRule] && N.plainRichText(patch[P.taskRule])) || N.plainRichText(page.properties[P.taskRule])) + '\n분야태그=' + was);
  }
  function join(page, key, patch) {
    const rule = N.plainRichText(page.properties[P.taskRule]);
    if (!keyOf(page)) patch[P.taskGenKey] = N.richText(prefix + key);
    if (!N.hasMarker(page, P.taskRule)) patch[P.taskRule] = N.richText(N.withoutWait((patch[P.taskRule] && N.plainRichText(patch[P.taskRule])) || rule) + '\n' + N.MARKER);  // 앱에서 빠져 있던 동안의 일은 알 수 없다
    known[bare(page.id)] = true;
    return N.updatePage(page.id, patch);
  }
  await N.runWithConcurrency(olds, label.fresh && !created ? 1 : 2, async function (s) {
    if (late()) return;
    try {
      const done = {};
      for (const k of have[bare(s.page.id)] || []) {
        const t = N.mapTaskPage(k);
        if (!N.STEPS.some(function (st) { return st.key === t.step; }) || done[t.step]) continue;
        done[t.step] = true;
        rows[s.slot + ':' + t.step] = k;
        const patch = {};
        const d = dues(s)[t.step];
        const h = helper(t.step);
        // 이미 시작한 원고·촬영·편집에 적힌 날짜는 덮어쓰지 않는다. 업로드일은 화면에서 편마다 보고 정한 날짜다
        if (d && t.status !== '완료' && !(t.status !== '대기' && t.due && t.step !== 'upload')) patch[P.taskDue] = N.dateProp(t.step === 'shoot' && time ? d + 'T' + time + ':00+09:00' : d);
        if (t.assignee === '미배정' && h.name !== '미배정' && t.status !== '완료') {
          if (h.ids.length) patch[P.taskPeople] = N.peopleProp(h.ids);
          else patch[P.taskRule] = N.richText(N.withAssignee(N.plainRichText(k.properties[P.taskRule]), h.name));
        }
        if (!N.relationIds(k.properties[P.taskClientLink]).length) patch[P.taskClientLink] = N.relationProp([client.id]);
        if (S.fieldOf(s.page)) { patch[P.taskClientLink] = N.relationProp([client.id]); claim(k, patch); }
        await join(k, s.slot + ':' + t.step, patch);
      }
      // 상위 릴스는 마지막에 묶는다. 중간에 멈추면 아직 고를 수 있는 릴스로 남는다
      const top = {};
      if (s.upload) top[P.taskDue] = N.dateProp(s.upload);
      top[P.taskRound] = N.selectProp(round);
      top[P.taskRoundOrder] = N.numberProp(s.order);
      top[P.taskRoundStart] = N.dateProp(start);
      top[P.taskRoundEnd] = N.dateProp(end);
      top[P.taskGoal] = N.numberProp(slots.length);
      if (!N.relationIds(s.page.properties[P.taskClientLink]).length) top[P.taskClientLink] = N.relationProp([client.id]);
      if (!N.isReel(s.page) || reelNo(s.page) !== s.no) {
        top[P.taskTitle] = N.titleProp(renumber(N.pageTitle(s.page), s.no));
        // 드라이브 폴더와 직접 적은 캘린더 일정에는 전 번호가 적혀 있어, 이어서 찾을 수 있게 남긴다
        top[P.taskRule] = N.richText((N.plainRichText(s.page.properties[P.taskRule]).replace(N.WAS_NO, '') + (N.isReel(s.page) ? '\n전번호=' + reelNo(s.page) : '')).trim());
      }
      if (S.fieldOf(s.page)) claim(s.page, top);
      await join(s.page, s.slot + ':parent', top);
    } catch (e) { errors.push(e.message); }
  });
  const kids = [];
  slots.forEach(function (s) {
    if (s.page) N.STEPS.forEach(function (st) { if (!rows[s.slot + ':' + st.key]) kids.push({ s: s, st: st }); });
  });
  await N.runWithConcurrency(kids, label.fresh && !created ? 1 : 3, async function (k) {
    if (late()) return;
    const st = k.st;
    const h = helper(st.key);
    const name = h.name;
    const due = dues(k.s)[st.key];
    const props = base(k.s.slot + ':' + st.key, st.stage, name, due, st.key === 'shoot' ? time : '');
    if (h.ids.length) props[P.taskPeople] = N.peopleProp(h.ids);
    props[P.taskTitle] = N.titleProp(st.stage);
    props[P.taskParent] = N.relationProp([k.s.page.id]);
    try { known[bare((await N.createPage('task', props)).id)] = true; created += 1; } catch (e) { errors.push(e.message); }
  });
  if (left && !errors.length) return { more: true, seen: Object.keys(known).length };
  // 테스트로 진행한 샘플도 정식 회차를 시작하면 이 대표님 이름으로 바꾼다. 회차·날짜는 테스트 때 그대로 두고, 편수에도 넣지 않는다
  const samples = errors.length ? [] : tests.filter(S.fieldOf);
  if (samples.length) {
    const by = await kidsOf(samples.map(function (p) { return p.id; }));
    const rest = samples.reduce(function (list, p) { return list.concat(by[bare(p.id)] || []); }, []).concat(samples);
    await N.runWithConcurrency(rest, 3, async function (p) {
      const patch = {};
      claim(p, patch);
      try { if (Object.keys(patch).length) await N.updatePage(p.id, patch); } catch (e) { errors.push(e.message); }
    });
  }
  // 테스트 회차인지 정식 회차인지는 회차를 만들 때 고른 값만 따른다(2026-12-31 사용자 결정)
  const state = body.test === true ? '테스트 진행' : !client.status || ['계약만료', '테스트 진행'].indexOf(client.status) >= 0 ? '진행 중' : client.status;
  if (!errors.length && state !== client.status) {
    const patch = {};
    patch[P.clientCheckStatus] = N.selectProp(state);
    try { await N.updatePage(client.id, patch); } catch (e) { errors.push(e.message); }
  }
  if (errors.length) {
    throw bad('노션에 일부만 만들었어요. 다시 누르면 남은 것만 이어서 만들어요. (' + errors[0] + ')', 502);
  }
  return { round: round, created: created, used: olds.length, reels: slots.map(function (s) { return { id: s.page.id, no: s.no, url: N.pageUrl(s.page) }; }) };
}

/* 드라이브 폴더용: 편수가 맞을 때까지 잠깐 기다린다 */
async function loadRound(client, body) {
  const start = day(body.start, '시작일');
  const want = Math.min(99, Math.max(1, Number(body.count) || 1));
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

/* 방금 만든 행은 노션 검색에 조금 늦게 나올 수 있어 다 보일 때까지 잠깐 기다린다 */
async function findRound(client, body) {
  const prefix = prefixOf(client, day(body.start, '시작일'));
  const want = Math.min(99, Math.max(1, Number(body.count) || 1));
  let g = null;
  for (let i = 0; i < 5; i += 1) {
    if (i) await new Promise(function (ok) { setTimeout(ok, 1500); });
    const state = await N.buildState();
    g = Y.roundsOf(state).filter(function (x) { return x.prefix === prefix; })[0];
    // 한 일정을 다른 회차의 릴스와 함께 쓸 수 있어 같은 대표님의 다른 회차도 본다
    if (g) g.others = Y.roundsOf(Y.withoutStopped(state)).filter(function (x) { return x.prefix !== prefix && x.prefix.indexOf('round:' + bare(client.id) + ':') === 0; });
    if (g && (!g.made || (g.reels.length >= want && g.reels.every(function (r) { return r.steps.script && r.steps.shoot && r.steps.upload; })))) return g;
  }
  throw bad('노션에서 이 회차의 릴스를 아직 다 읽지 못했어요. 잠시 뒤 다시 시도해 주세요.', 502);
}
async function makeEvents(client, body) {
  const cfg = google();
  const g = await findRound(client, body);
  const token = await D.accessToken(cfg, C.SCOPE);
  // 캘린더에서 먼저 옮겨 둔 날짜가 있으면 노션에 넣고 나서 맞춘다. 순서가 바뀌면 옮긴 날짜가 지워진다
  await Y.pullRound(token, g.prefix, client.name, g.reels);
  const plan = askedPlan(C.planOf(g.prefix, client.name, g.reels), body.shoots);
  const others = g.others.reduce(function (all, o) {
    return all.concat(C.planOf(o.prefix, client.name, o.reels).filter(function (x) { return x.step === 'shoot'; }).map(function (x) { return Object.assign({ round: o.prefix }, x); }));
  }, []);
  const out = await C.syncEvents(token, g.prefix, plan, others);
  // 고른 일정에만 시간이 있으면 노션에도 적는다
  for (const x of out.timed) for (const r of x.item.reels) await Y.saveDue(r.steps.shoot, x.item.date, x.time);
  // 일부만 맞췄어도 이어진 일정을 자동 확인이 보도록 표시부터 남긴다
  if (out.created + out.linked + out.moved || !out.errors.length) {
    await N.runWithConcurrency(g.reels.filter(function (r) { return !r.linked; }), 3, async function (r) {
      const page = await N.getPage(r.id);
      const patch = {};
      patch[P.taskRule] = N.richText(N.plainRichText(page.properties[P.taskRule]) + ' · 캘린더=등록');
      await N.updatePage(r.id, patch);
    });
  }
  if (out.errors.length) throw bad((out.created + out.linked + out.moved ? out.created + out.linked + out.moved + '건은 맞췄어요. ' : '') + out.errors.join(' '), 502);
  return { created: out.created, linked: out.linked, moved: out.moved, timed: out.timed.length };
}
/* 사람이 방금 촬영일을 직접 저장한 촬영에 표시한다. 자동 확인과 다른 저장은 shoots를 보내지 않는다 */
function askedPlan(plan, shoots) {
  const asked = {};
  (Array.isArray(shoots) ? shoots : []).slice(0, 99).forEach(function (s) {
    if (!s || !s.id) return;
    const event = String(s.event || '');
    if (event && !/^[\w-]{5,200}$/.test(event)) throw bad('고른 캘린더 일정을 찾지 못했어요. 다시 골라 주세요.');
    asked[bare(s.id)] = { event: event };
  });
  plan.forEach(function (x) {
    if (x.step !== 'shoot') return;
    x.reels.forEach(function (r) {
      const hit = asked[bare(r.steps.shoot.id)];
      if (!hit) return;
      x.asked = true;
      x.event = x.event || hit.event;
    });
  });
  return plan;
}
/* 촬영일을 고를 때 보여 줄, 이 대표님 이름으로 적힌 촬영 일정. '릴스 촬영이 아니에요'로 뺀 일정은 넣지 않는다 */
async function shoots(client) {
  const cfg = D.driveConfig();
  if (!cfg || !C.calendarId('shoot')) return { configured: false, events: [] };
  const no = 'event:' + bare(client.id) + ':';
  const mine = 'round:' + bare(client.id) + ':';
  const got = await Promise.all([
    N.queryMarkedPages('client', P.clientSummary),
    roundRows(no),
    D.accessToken(cfg, C.SCOPE).then(function (token) { return C.shootsIn(token, Y.dayKst(Y.SHOOT_FROM), Y.dayKst(Y.SHOOT_TO)); }),
  ]);
  const clients = got[0].map(N.mapClientPage);
  const skip = got[1].map(function (p) { return keyOf(p).slice(no.length); });
  return { configured: true, events: got[2].filter(function (e) {
    if (e.key) return e.round.indexOf(mine) === 0;
    const who = Y.clientOf(clients, e.title);
    return !!who && D.bareName(who.name) === client.name && skip.indexOf(e.id) < 0;
  }).map(function (e) { return { id: e.id, title: e.title, date: e.date, time: e.time, linked: !!e.key }; })
    .sort(function (a, b) { return a.date + a.time < b.date + b.time ? -1 : 1; }) };
}

/* 원고가 끝난 릴스만 만든다. 나머지는 원고를 완료할 때 api/tasks가 만든다 */
async function makeFolders(client, body) {
  const cfg = google();
  const all = await loadRound(client, body);
  const reels = all.filter(function (r) { return r.script && N.selectName(r.script.properties[P.taskStatus]) === '완료'; });
  let box = null;
  // 원고가 끝난 릴스가 없으면 번호만 맞추는 일이라, 대표님 폴더가 없어도 등록을 막지 않는다
  try { box = await F.openClient(cfg, client); } catch (e) { if (reels.length || !e.missing) throw e; return { folders: [] }; }
  const moved = await F.alignNumbers(box, all.map(function (r) { return r.parent; }));
  const out = moved.done.filter(function (x) { return !reels.some(function (r) { return r.parent.id === x.id; }); });
  for (const r of reels) {
    const was = moved.done.filter(function (x) { return x.id === r.parent.id; })[0];
    out.push(Object.assign(await F.linkFolder(box, r.parent, moved.found[r.parent.id]), was ? { was: was.was } : {}));
  }
  if (moved.errors.length) throw bad(moved.errors[0], 502);
  return { folders: out.sort(function (a, b) { return a.no - b.no; }) };
}

/* 회차마다 1행만 두는 기록. 답한 알림을 끄거나(완료), 정산·중지처럼 아직 남은 일을 적어 둔다(대기) */
const RECORDS = {
  skip: { key: 'extend', name: '연장 안 함', date: '다음 결제일', rule: '연장안함' },
  settle: { key: 'settle', name: '정산 완료', date: '회차 시작일', rule: '정산완료', over: true },
  unpaid: { key: 'settle', name: '정산 확인', date: '회차 시작일', rule: '정산확인', status: '대기' },
  insight: { key: 'insight', name: '인사이트 정리 완료', date: '회차 시작일', rule: '인사이트정리' },
  stop: { key: 'stop', name: '회차 중지', date: '회차 시작일', rule: '회차중지', status: '대기', over: true },
  resume: { key: 'stop', name: '회차 중지 해제', date: '회차 시작일', rule: '회차중지해제', over: true },
};
/* over: 이미 있는 기록도 새 답으로 바꾼다. amount: undefined면 적힌 금액을 그대로 둔다 */
async function keep(client, start, x, amount, over) {
  const key = x.key + ':' + bare(client.id) + ':' + start;
  const had = await roundRows(key);
  if (had.length && !x.over && !over) return;
  const props = {};
  props[P.taskTitle] = N.titleProp(x.name + ' (' + x.date + ' ' + Number(start.slice(5, 7)) + '/' + Number(start.slice(8)) + ')');
  props[P.taskStatus] = N.selectProp(x.status || '완료');
  function rule(old) {
    let n = amount;
    if (x.key !== 'settle') n = null;
    else if (n === undefined) { n = had.length ? N.amountOf(old) : null; if (n === null) n = client.price; }
    return N.richText(N.MARKER + ' 규칙=' + x.rule + (n === null ? '' : ' · 금액=' + n));
  }
  if (had.length) {
    for (const p of had) {
      props[P.taskRule] = rule(N.plainRichText(p.properties[P.taskRule]));
      await N.updatePage(p.id, props);
    }
    return;
  }
  props[P.taskRule] = rule('');
  props[P.taskClientLink] = N.relationProp([client.id]);
  const label = await L.clientLabel(client.title, client.id);
  if (label.name) props[P.taskClientName] = N.selectProp(label.name);
  props[P.taskGenKey] = N.richText(key);
  await N.createPage('task', props);
}
async function record(client, body) {
  await keep(client, day(body.start, '시작일'), RECORDS[body.do]);
  return {};
}

function money(v) {
  if (v === '' || v === null || v === undefined) return null;
  const n = Number(v);
  if (!Number.isInteger(n) || n < 0 || n > 1000000000) throw bad('금액은 숫자만 적어 주세요.');
  return n;
}
async function bill(client, body) {
  if (typeof body.paid !== 'boolean') throw bad('정산을 받았는지 골라 주세요.');
  await keep(client, day(body.start, '시작일'), body.paid ? RECORDS.settle : RECORDS.unpaid, money(body.amount), true);
  return {};
}
async function price(client, body) {
  const patch = {};
  patch[P.clientPrice] = N.numberProp(money(body.amount));
  await N.updatePage(client.id, patch);
  return {};
}

/* 이 회차의 앞으로 남은 캘린더 일정을 취소로 바꾼다. 이미 지났거나 끝난 일정은 기록이라 그대로 둔다 */
async function cancelEvents(client, start) {
  const cfg = D.driveConfig();
  if (!cfg || !C.REEL_STEPS.some(C.calendarId)) return;
  const prefix = prefixOf(client, start);
  const g = Y.roundsOf(await N.buildState()).filter(function (x) { return x.prefix === prefix; })[0];
  if (!g || !g.linked) return;
  const token = await D.accessToken(cfg, C.SCOPE);
  await Y.pullRound(token, prefix, client.name, g.reels);
  const today = N.todayKst();
  const out = await C.syncEvents(token, prefix, C.planOf(prefix, client.name, g.reels).filter(function (x) { return x.done || x.date < today; }));
  if (out.errors.length) throw bad('캘린더 일정을 취소하지 못했어요. ' + out.errors.join(' '), 502);
}
/* 앱에서 만든 월별 회차(cycle:)의 단계 행 */
async function appKids(client, app) {
  const month = String(app);
  if (!/^\d{4}-\d{2}$/.test(month)) throw bad('회차를 다시 골라 주세요.');
  return (await N.queryPages('task', { and: [{ property: P.taskGenKey, rich_text: { starts_with: 'cycle:' } }, { property: P.taskClientLink, relation: { contains: client.id } }] })).filter(function (p) {
    const m = /^cycle:.+:(\d{4}-\d{2}):\d+:[^:]+$/.exec(keyOf(p));
    return m && m[1] === month && N.hasMarker(p, P.taskRule);
  });
}
/* 중지하면 진행하던 릴스와 단계를 '대기'로 바꾸고, 다시 시작하면 원래 상태로 돌린다.
   원래 상태는 그 행의 일정 규칙에 적어 둔다. 완료한 것은 바꾸지 않는다. 중간에 멈춰도 다시 부르면 이어서 한다 */
const HELD = / · 중지전=\[([^\]]*)\]/;
const ENDED = / · 원래종료=(\d{4}-\d{2}-\d{2})/;
async function hold(client, start, app, on) {
  let rows = [];
  // 회차는 중지한 날 끝난 것으로 적는다. 그래야 다음 회차가 그다음 날부터 이어진다
  const today = N.todayKst();
  const last = today > start ? today : start;
  if (app) rows = await appKids(client, app);
  else {
    const all = (await loadTops(client, start)).all;
    const tops = all.filter(function (p) {
      return startOf(p) === start && N.relationIds(p.properties[P.taskClientLink]).some(function (id) { return bare(id) === bare(client.id); });
    });
    if (!on) {
      const end = tops.map(function (p) { const x = ENDED.exec(N.plainRichText(p.properties[P.taskRule])); return x ? x[1] : endOf(p); }).sort().pop() || '';
      if (all.some(function (p) { return startOf(p) && startOf(p) !== start && startOf(p) <= end && endOf(p) >= start; })) throw bad('이 회차 다음에 새 회차가 이미 있어 다시 시작할 수 없어요.', 409);
    }
    const by = await kidsOf(tops.map(function (p) { return p.id; }));
    rows = tops.slice();
    tops.forEach(function (p) { rows = rows.concat((by[bare(p.id)] || []).filter(function (k) { return C.REEL_STEPS.concat('edit').indexOf(N.mapTaskPage(k).step) >= 0; })); });
  }
  const errors = [];
  await N.runWithConcurrency(rows, 3, async function (p) {
    const status = N.selectName(p.properties[P.taskStatus]);
    const old = N.plainRichText(p.properties[P.taskRule]);
    let text = old;
    const patch = {};
    if (on) {
      if (status && status !== '대기' && status !== '완료') {
        patch[P.taskStatus] = N.selectProp('대기');
        text = text.replace(HELD, '') + ' · 중지전=[' + status + ']';
      }
      if (startOf(p) === start && endOf(p) > last && !ENDED.test(text)) {
        patch[P.taskRoundEnd] = N.dateProp(last);
        text += ' · 원래종료=' + endOf(p);
      }
    } else {
      const held = HELD.exec(text);
      const ended = ENDED.exec(text);
      // 중지한 동안 사람이 노션에서 바꾼 상태는 그대로 둔다
      if (held && status === '대기') patch[P.taskStatus] = N.selectProp(held[1]);
      if (ended) patch[P.taskRoundEnd] = N.dateProp(ended[1]);
      text = text.replace(HELD, '').replace(ENDED, '');
    }
    if (text === old) return;
    patch[P.taskRule] = N.richText(text);
    try { await N.updatePage(p.id, patch); } catch (e) { errors.push(e.message); }
  });
  if (errors.length) throw bad('일부 릴스의 상태를 바꾸지 못했어요. 다시 누르면 남은 것만 이어서 해요. (' + errors[0] + ')', 502);
}
async function stop(client, body) {
  const start = day(body.start, '시작일');
  // 일정부터 취소한다. 중지 기록이 먼저 남으면 실패했을 때 일정만 살아 있는 채로 숨는다
  await cancelEvents(client, start);
  await hold(client, start, body.app, true);
  await keep(client, start, RECORDS.stop);
  return {};
}
async function resume(client, body) {
  const start = day(body.start, '시작일');
  await hold(client, start, body.app, false);
  await keep(client, start, RECORDS.resume);
  const prefix = prefixOf(client, start);
  const g = Y.roundsOf(await N.buildState()).filter(function (x) { return x.prefix === prefix; })[0];
  if (g && g.linked && D.driveConfig()) {
    try { await makeEvents(client, { start: start, count: 1 }); } catch (e) { return { warn: '회차는 다시 시작했어요. ' + e.message }; }
  }
  return {};
}

/* 회차 기간 바꾸기. 시작일은 생성 키와 캘린더 표식에도 들어 있어 함께 바꾼다.
   상위 릴스를 마지막에 바꾸므로, 중간에 멈춰도 같은 값으로 다시 부르면 남은 것만 이어서 한다 */
async function period(client, body) {
  const start = day(body.start, '시작일');
  const from = day(body.from, '새 시작일');
  const to = day(body.to, '새 종료일');
  if (days(from, to) < 1 || days(from, to) > 62) throw bad('종료일은 시작일 다음 날부터 62일 안에서 골라 주세요.');
  const all = (await loadTops(client, start)).all;
  const old = all.filter(function (p) {
    return startOf(p) === start && N.relationIds(p.properties[P.taskClientLink]).some(function (id) { return bare(id) === bare(client.id); });
  });
  if (!old.length) throw bad('노션에서 이 회차를 찾지 못했어요. 새로고침해서 확인해 주세요.', 404);
  const name = N.selectName(old[0].properties[P.taskRound]);
  // 앞선 시도에서 이미 바뀐 릴스
  const moved = all.filter(function (p) { return old.indexOf(p) < 0 && startOf(p) === from && endOf(p) === to && N.selectName(p.properties[P.taskRound]) === name; });
  if (all.some(function (p) { return old.indexOf(p) < 0 && moved.indexOf(p) < 0 && startOf(p) && startOf(p) <= to && endOf(p) >= from; })) {
    throw bad('바꾸려는 기간이 다른 회차와 겹쳐요.', 409);
  }
  const who = bare(client.id) + ':';
  if ((await roundRows('stop:' + who + start)).some(function (p) { return N.selectName(p.properties[P.taskStatus]) !== '완료'; })) throw bad('중지한 회차예요. 다시 시작한 뒤 바꿔 주세요.', 409);
  const errors = [];
  async function each(list, job) {
    await N.runWithConcurrency(list, 3, async function (p) {
      const patch = job(p);
      try { if (Object.keys(patch).length) await N.updatePage(p.id, patch); } catch (e) { errors.push(e.message); }
    });
    if (errors.length) throw bad('일부만 바꿨어요. 다시 저장하면 남은 것만 이어서 바꿔요. (' + errors[0] + ')', 502);
  }
  function rekey(p, a, b) {
    const patch = {};
    if (a !== b && keyOf(p).indexOf(a) === 0) patch[P.taskGenKey] = N.richText(b + keyOf(p).slice(a.length));
    return patch;
  }
  const a = prefixOf(client, start);
  const b = prefixOf(client, from);
  if (a !== b) {
    const cfg = D.driveConfig();
    if (cfg && C.REEL_STEPS.some(C.calendarId)) await C.retag(await D.accessToken(cfg, C.SCOPE), a, b);
    const by = await kidsOf(old.map(function (p) { return p.id; }));
    let kids = [];
    old.forEach(function (p) { kids = kids.concat(by[bare(p.id)] || []); });
    await each(kids, function (p) { return rekey(p, a, b); });
    for (const k of ['settle', 'stop', 'insight']) {
      await each(await roundRows(k + ':' + who + start), function (p) {
        const patch = rekey(p, k + ':' + who + start, k + ':' + who + from);
        patch[P.taskTitle] = N.titleProp(N.pageTitle(p).replace(/\(회차 시작일 [^)]*\)/, '(회차 시작일 ' + Number(from.slice(5, 7)) + '/' + Number(from.slice(8)) + ')'));
        return patch;
      });
    }
  }
  await each(old, function (p) {
    const patch = rekey(p, a, b);
    patch[P.taskRoundStart] = N.dateProp(from);
    patch[P.taskRoundEnd] = N.dateProp(to);
    return patch;
  });
  return {};
}

function bareRule(text) {
  return text.split(N.MARKER).join('').replace(/ · 캘린더=등록/g, '').replace(/규칙=연장등록/g, '').replace(HELD, '').replace(ENDED, '').replace(N.WAS_NO, '').trim();
}
async function remove(client, body) {
  const start = day(body.start, '시작일');
  const errors = [];
  let tops = [];
  let kids = [];
  let samples = [];
  if (body.app) {
    kids = await appKids(client, body.app);
  } else {
    tops = (await loadTops(client, start)).all.filter(function (p) {
      return startOf(p) === start && N.hasMarker(p, P.taskRule) && N.relationIds(p.properties[P.taskClientLink]).some(function (id) { return bare(id) === bare(client.id); });
    });
    const by = await kidsOf(tops.map(function (p) { return p.id; }));
    tops.forEach(function (p) {
      kids = kids.concat(by[bare(p.id)] || []);
      if (S.fieldOf(p)) samples.push({ top: p, kids: by[bare(p.id)] || [] });
    });
  }
  // 정식 회차를 지우면 함께 보이던 테스트 샘플의 이름도 테스트 때처럼 분야 이름으로 돌린다
  let tests = [];
  if (tops.length && !tops.some(isTest)) {
    tests = testsBefore(client, (await loadTops(client, start)).all, start).filter(S.tagBefore);
    const by = await kidsOf(tests.map(function (p) { return p.id; }));
    tests = tests.reduce(function (list, p) { return list.concat(by[bare(p.id)] || []); }, []).filter(S.tagBefore).concat(tests);
  }
  const records = [];
  for (const k of ['settle', 'stop', 'insight']) records.push.apply(records, await roundRows(k + ':' + bare(client.id) + ':' + start));
  if (!tops.length && !kids.length && !records.length) throw bad('노션에서 이 회차를 찾지 못했어요. 새로고침해서 확인해 주세요.', 404);
  const uploaded = tops.some(function (p) { return N.selectName(p.properties[P.taskStatus]) === '완료'; }) ||
    kids.some(function (p) { const t = N.mapTaskPage(p); return t.step === 'upload' && t.status === '완료'; });
  if (uploaded) throw bad('이미 업로드한 릴스가 있어 지울 수 없어요. 회차 중지를 써 주세요.', 409);

  if (tops.length) await cancelEvents(client, start);
  async function each(list, job) {
    await N.runWithConcurrency(list, 3, async function (p) { try { await job(p); } catch (e) { errors.push(e.message); } });
    if (errors.length) throw bad('일부만 지웠어요. 다시 누르면 남은 것만 이어서 지워요. (' + errors[0] + ')', 502);
  }
  function trash(p) { return N.archivePage(p.id); }
  await each(tests, function (p) {
    const patch = {};
    patch[P.taskClientName] = N.selectProp(S.tagBefore(p));
    patch[P.taskRule] = N.richText(N.plainRichText(p.properties[P.taskRule]).replace(/\n?분야태그=[^·|\n]*/g, ''));
    return N.updatePage(p.id, patch);
  });
  // 샘플 릴스는 지우지 않고 원래 분야로 돌려놓는다
  const count = tops.length;
  await each(samples, function (x) { return S.giveBack(x.top, x.kids); });
  samples.forEach(function (x) {
    tops = tops.filter(function (p) { return p !== x.top; });
    kids = kids.filter(function (p) { return x.kids.indexOf(p) < 0; });
  });
  // 상위 릴스는 단계 다음에 처리한다. 중간에 멈춰도 다시 불러 이어서 할 수 있다
  if (body.keep === true && !body.app) {
    await each(kids, function (p) {
      const patch = {};
      patch[P.taskGenKey] = N.richText('');
      patch[P.taskRule] = N.richText(bareRule(N.plainRichText(p.properties[P.taskRule])));
      if (N.mapTaskPage(p).status !== '완료') patch[P.taskDue] = N.dateProp('');
      return N.updatePage(p.id, patch);
    });
    await each(tops, function (p) {
      const patch = {};
      patch[P.taskGenKey] = N.richText('');
      patch[P.taskRule] = N.richText(bareRule(N.plainRichText(p.properties[P.taskRule])));
      patch[P.taskDue] = N.dateProp('');
      patch[P.taskRound] = { select: null };
      patch[P.taskRoundOrder] = N.numberProp(null);
      patch[P.taskRoundStart] = N.dateProp('');
      patch[P.taskRoundEnd] = N.dateProp('');
      patch[P.taskGoal] = N.numberProp(null);
      return N.updatePage(p.id, patch);
    });
  } else {
    await each(kids.filter(function (p) { return N.hasMarker(p, P.taskRule); }), trash);
    await each(tops, trash);
  }
  await each(records, trash);
  return { reels: count, returned: samples.length };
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
  const label = await L.clientLabel(client.title, client.id);
  if (label.name) props[P.taskClientName] = N.selectProp(label.name);
  props[P.taskStatus] = N.selectProp('완료');
  props[P.taskGenKey] = N.richText(key);
  props[P.taskRule] = N.richText(N.MARKER + ' 규칙=캘린더제외');
  await N.createPage('task', props);
  return {};
}

/* 계약 만료: 클라이언트 DB의 확인 상태만 바꾼다. 릴스·캘린더는 그대로 두고, 새 회차를 시작하면 다시 진행 중이 된다(2026-12-31 사용자 결정) */
async function expire(client) {
  if (client.renaming) throw bad('대표님 이름 수정이 덜 끝났어요. 먼저 마친 뒤 다시 눌러 주세요.', 409);
  if (client.status === '계약만료') return {};
  const patch = {};
  patch[P.clientCheckStatus] = N.selectProp('계약만료');
  await N.updatePage(client.id, patch);
  return {};
}
const JOBS = { expire: expire, spare: spare, reels: makeReels, calendar: makeEvents, shoots: shoots, folders: makeFolders, skip: record, settle: record, unpaid: record, insight: record, bill: bill, period: period, price: price, stop: stop, resume: resume, remove: remove, rename: R.rename, notshoot: notShoot };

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
