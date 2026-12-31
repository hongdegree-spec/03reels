'use strict';

/**
 * /api/clients
 * - GET ?candidates=1: 노션 클라이언트 DB에 있지만 이 앱에 아직 안 보이는 대표님 목록(불러오기 후보).
 * - POST: 클라이언트 DB 행 1건 + 업무DB 하위 할 일 N건(편수 × 4단계) 생성.
 *         link_id가 있으면 새 행을 만들지 않고 그 기존 노션 행에 일정을 채워 연결한다(연동=기존행).
 *         client_only: true면 대표님 행만 만들고(또는 연결하고) 업무 행은 만들지 않는다. 회차는 이어서 /api/extend로 등록한다.
 *         바꾸기 전 값은 진행 요약의 '이전=' 뒤에 남겨 둔다.
 *         일정 생성 키(cycle:{name}:{YYYY-MM}:{NN}:{step})가 이미 있으면 건너뛴다 → 중복 0건.
 * - DELETE: 이 웹 앱이 표시한 클라이언트(진행 요약에 [웹앱등록])를 삭제한다. 연결된 업무DB 행의 `일정 규칙`에서
 *           [웹앱등록]만 떼어 화면에서 빼고, 마지막에 클라이언트 DB 행을 휴지통으로 보낸다. 업무DB 행은 지우지 않는다.
 *           노션을 바꾸기 전에 구글 캘린더에서 이 대표님의 앱 일정 중 오늘부터 남은 것을 지운다. 실패하면 거기서 멈춘다.
 *           많으면 { more: true, left }를 돌려주고, 같은 요청을 다시 받으면 남은 것부터 이어 간다. left는 노션 줄 수이고, what: 'calendar'면 캘린더 일정 수다.
 */

const N = require('./_notion');
const D = require('./_drive');
const L = require('./_label');
const C = require('./_calendar');

function normalizeClientInput(body) {
  const rawName = body && body.name != null ? String(body.name) : '';
  const name = rawName.trim().replace(/\s+/g, ' ');
  if (!name) return { error: '대표님명을 입력해 주세요.' };
  if (name.length > 40) return { error: '대표님명은 40자 이내로 입력해 주세요.' };

  const field = body && body.field != null ? String(body.field).trim() : '';
  if (field.length > 20 || /[·,\n]/.test(field)) return { error: '샘플 분야를 다시 골라 주세요.' };

  let monthly = 4;
  if (body && body.monthly_count != null && body.monthly_count !== '') {
    const n = Number(body.monthly_count);
    if (isFinite(n)) monthly = Math.round(n);
  }
  monthly = Math.min(99, Math.max(1, monthly));

  // 계약 시작일로 일정을 잡는다. 종료일을 안 보내면 그날부터 한 달. 예전 방식(첫 업로드일)도 API로는 받는다
  const startRaw = body && body.contract_start != null ? String(body.contract_start).trim() : '';
  if (startRaw && !N.parseYmd(startRaw)) return { error: '계약 시작일을 YYYY-MM-DD 형식으로 입력해 주세요.' };
  if (body && body.client_only === true && !startRaw) return { error: '계약 시작일을 선택해 주세요.' };
  const endRaw = startRaw && body.contract_end != null ? String(body.contract_end).trim() : '';
  if (endRaw && !N.parseYmd(endRaw)) return { error: '계약 종료일을 YYYY-MM-DD 형식으로 입력해 주세요.' };
  if (endRaw && N.periodBad(startRaw, endRaw)) return { error: N.periodBad(startRaw, endRaw) };
  const firstRaw =
    body && body.first_upload != null && String(body.first_upload).trim() !== ''
      ? String(body.first_upload).trim()
      : '2027-01-19';
  if (!startRaw && !N.parseYmd(firstRaw)) return { error: '첫 업로드일을 YYYY-MM-DD 형식으로 입력해 주세요.' };

  let cadence = body && body.cadence != null ? String(body.cadence).trim() : 'weekly';
  if (!N.CADENCES[cadence]) cadence = 'weekly';

  const shootRaw = body && body.shoot_date != null ? String(body.shoot_date).trim() : '';
  if (shootRaw && !N.parseYmd(shootRaw)) return { error: '촬영일을 YYYY-MM-DD 형식으로 입력해 주세요.' };
  const endYmd = startRaw ? endRaw || N.monthEndYmd(startRaw) : '';
  if (startRaw && shootRaw && (shootRaw < startRaw || shootRaw > endYmd)) return { error: '촬영일은 계약 기간(' + startRaw + '~' + endYmd + ') 안에서 골라 주세요.' };

  const linkId = body && body.link_id != null ? String(body.link_id).trim() : '';
  if (linkId && !/^[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}$/i.test(linkId)) return { error: '불러올 노션 행을 다시 골라 주세요.' };

  return { name: name, monthly_count: monthly, first_upload: startRaw ? '' : firstRaw, contract_start: startRaw, contract_end: endRaw, cadence: cadence, shoot_date: shootRaw, field: field, force: !!body && body.force === true, client_only: !!body && body.client_only === true, link_id: linkId };
}

/* ------------------------------------------------------------------ */
/* 기존 노션 행 불러오기 (연동=기존행)                                      */
/* ------------------------------------------------------------------ */

/** 이 앱에 이미 등록된 대표님인지: [웹앱등록] 표시가 있으면 계약만료·화면 숨김과 상관없이 등록된 것으로 본다
 *  (2026-12-31 사용자 결정: 불러오기 목록에는 마감 여부와 상관없이 앱에 없는 대표님만 보인다) */
function isInApp(page) {
  return N.hasMarker(page, N.P.clientSummary);
}

/** 이 클라이언트 DB의 행인지 (다른 DB 페이지 id를 넣어도 건드리지 않게) */
function isClientDbPage(page) {
  const cfg = N.notionConfig();
  const par = (page && page.parent) || {};
  return N.sameId(par.data_source_id, cfg.clientDsId) || N.sameId(par.database_id, cfg.clientDbId);
}

/** 관계 칸 전체. 페이지 응답에는 25개까지만 오므로 더 있으면 속성 조회로 끝까지 읽는다 */
async function allRelationIds(page, propName) {
  const prop = page && page.properties && page.properties[propName];
  const first = N.relationIds(prop);
  if (!prop || !prop.id || (!prop.has_more && first.length < 25)) return first;
  const out = [];
  let cursor = '';
  for (let i = 0; i < 40; i += 1) {
    const q = '/pages/' + encodeURIComponent(page.id) + '/properties/' + encodeURIComponent(prop.id) + '?page_size=100' + (cursor ? '&start_cursor=' + encodeURIComponent(cursor) : '');
    const res = await N.notionRequest(q, { method: 'GET' });
    (res && Array.isArray(res.results) ? res.results : []).forEach(function (r) { if (r && r.relation && r.relation.id) out.push(r.relation.id); });
    if (res && res.has_more && res.next_cursor) cursor = res.next_cursor; else break;
  }
  return out;
}

function numberOf(prop) { return prop && typeof prop.number === 'number' ? prop.number : null; }

/** 연결 전에 이 앱이 바꾸는 칸들의 값 */
function snapshotOf(page) {
  const pr = page.properties || {};
  return {
    m: numberOf(pr[N.P.clientMonthly]),
    f: N.dateStart(pr[N.P.clientFirstUpload]),
    w: N.dateStart(pr[N.P.clientScriptDate]),
    s: N.dateStart(pr[N.P.clientShootDate]),
    c: N.dateStart(pr[N.P.clientContractStart]),
    k: N.selectName(pr[N.P.clientCheckStatus]),
    p: N.plainRichText(pr[N.P.clientPeriod]).slice(0, 300),
    y: N.plainRichText(pr[N.P.clientSummary]).slice(0, 600),
  };
}
function encodeSnap(snap) {
  let b = Buffer.from(JSON.stringify(snap), 'utf8').toString('base64');
  if (b.length > 1300) { snap = Object.assign({}, snap, { y: snap.y.slice(0, 150), p: snap.p.slice(0, 100) }); b = Buffer.from(JSON.stringify(snap), 'utf8').toString('base64'); }
  return b;
}
/** 이미 연결했던 행이면 처음 남긴 값을 그대로 쓴다(두 번 연결해도 원래 값을 잃지 않게) */
function linkTail(page) {
  const summary = N.plainRichText(page.properties && page.properties[N.P.clientSummary]);
  const kept = summary.indexOf(N.LINK_MARK) !== -1 ? /이전=[A-Za-z0-9+/=]+/.exec(summary) : null;
  return ' · ' + N.LINK_MARK + ' · ' + (kept ? kept[0] : '이전=' + encodeSnap(snapshotOf(page)));
}

/** 불러오기 후보: 클라이언트 DB에 있지만 이 앱에 안 보이는 대표님 */
async function handleCandidates(req, res) {
  const cfg = N.notionConfig();
  if (!cfg.token) return N.send(res, 503, { ok: false, configured: false, error: N.NOT_CONFIGURED_MSG });
  const pages = await N.queryPages('client', undefined);
  const list = pages.filter(function (p) { return !isInApp(p); }).map(function (p) {
    const c = N.mapClientPage(p);
    const test = p.properties && p.properties['테스트용'];
    const rel = p.properties && p.properties[N.P.clientTaskLink];
    const n = N.relationIds(rel).length;
    return {
      id: c.id,
      name: c.name,
      check_status: c.check_status,
      test: !!(test && test.checkbox === true),
      monthly_count: c.monthly_count,
      first_upload: c.first_upload,
      contract_start: c.contract_start,
      shoot_date: c.shoot_date,
      task_count: rel && rel.has_more ? n + '+' : n,
      ended: c.check_status === '계약만료',
      notion_url: c.notion_url,
      created_time: c.created_time,
    };
  });
  list.sort(function (a, b) {
    if (a.ended !== b.ended) return a.ended ? 1 : -1;
    return String(b.created_time).localeCompare(String(a.created_time));
  });
  return N.send(res, 200, { ok: true, candidates: list });
}

/** 고른 기존 행을 확인한다. 문제가 있으면 { status, error } */
async function linkTarget(id) {
  let page;
  try { page = await N.getPage(id); } catch (e) { page = null; }
  if (!page || page.archived === true || page.in_trash === true || !isClientDbPage(page)) {
    return { status: 404, error: '고른 대표님을 노션 클라이언트 DB에서 찾지 못했어요. 목록을 새로 불러와 주세요.' };
  }
  if (isInApp(page)) return { status: 409, error: '‘' + N.pageTitle(page) + '’ 대표님은 이미 웹사이트에 등록돼 있어요. 대표님 탭(계약만료는 아래 묶음)에서 확인해 주세요.' };
  if (!N.pageTitle(page).trim()) return { status: 400, error: '노션 행에 대표님명이 비어 있어요. 노션에서 이름을 먼저 적어 주세요.' };
  return { page: page };
}

async function handlePost(req, res) {
  const body = N.readJson(req);
  const input = normalizeClientInput(body);
  if (input.error) return N.send(res, 400, { ok: false, error: input.error });

  const cfg = N.notionConfig();
  if (!cfg.token) return N.send(res, 503, { ok: false, configured: false, error: N.NOT_CONFIGURED_MSG });

  // 기존 노션 행을 불러와 연결: 이름은 노션 행 이름을 그대로 쓴다(이름·폴더·결제 칸은 건드리지 않는다)
  let linkPage = null;
  if (input.link_id) {
    const t = await linkTarget(input.link_id);
    if (t.error) return N.send(res, t.status, { ok: false, error: t.error });
    linkPage = t.page;
    input.name = N.pageTitle(linkPage).trim().replace(/\s+/g, ' ');
  }

  const cycle = N.buildCycle(input);

  // 1) 기존 마커 행을 먼저 조회해 중복 생성 방지 키 확보
  const both = await Promise.all([
    N.queryMarkedPages('client', N.P.clientSummary),
    N.queryMarkedPages('task', N.P.taskRule),
  ]);
  const clientPages = both[0];
  const taskPages = both[1];

  const existingKeys = new Set();
  taskPages.forEach(function (p) {
    const key = N.plainRichText(p.properties && p.properties[N.P.taskGenKey]);
    if (key) existingKeys.add(key);
  });

  // 같은 이름 + 같은 첫 업로드일로 이미 등록된 웹앱 클라이언트가 있으면 그 행을 재사용(재시도 멱등)
  const existingClient =
    clientPages.find(function (p) {
      const title = N.pageTitle(p);
      const summary = N.plainRichText(p.properties && p.properties[N.P.clientSummary]);
      return title === cycle.name && (cycle.rule ? summary.indexOf('기간 ' + cycle.contractStart + '~') !== -1 : summary.indexOf('첫 업로드 ' + cycle.firstUpload) !== -1);
    }) || null;

  // 같은 대표님이 노션에 이미 있으면 새로 만들기 전에 먼저 알린다. 그래도 만들겠다고 하면(force) 만든다
  if (!linkPage && !existingClient && !input.force) {
    const who = D.bareName(cycle.name);
    const same = who ? (await N.queryPages('client', { property: N.P.clientName, title: { contains: who } })).filter(function (p) { return D.bareName(N.pageTitle(p)) === who; }) : [];
    if (same.length) {
      const reels = await N.queryPages('task', { and: [{ or: same.slice(0, 20).map(function (p) { return { property: N.P.taskClientLink, relation: { contains: p.id } }; }) }, { property: N.P.taskParent, relation: { is_empty: true } }] });
      const n = reels.filter(function (p) { return /^릴스\s*_?\s*\d+/.test(N.pageTitle(p)); }).length;
      const match = same.filter(function (p) { return !isInApp(p); }).map(function (p) { return { id: p.id, name: N.pageTitle(p) }; });
      return N.send(res, 409, { ok: false, exists: true, match: match, error: '노션에 ‘' + who + '’ 대표님이 이미 있어요' + (n ? '(릴스 ' + n + '편)' : '') + '. 새로 만들면 겹쳐요. ' + (match.length ? '아래 버튼으로 그 행과 연결하시거나, ' : '') + '그래도 새로 만들려면 한 번 더 눌러 주세요.' });
    }
  }

  // 샘플 원고를 쓰는 테스트 대표님은 대표님 행만 만든다. 릴스는 첫 회차를 시작할 때 샘플에서 고른다
  if (input.field && linkPage) {
    const props = {};
    props[N.P.clientMonthly] = N.numberProp(input.monthly_count);
    props[N.P.clientCheckStatus] = N.selectProp('테스트 진행');
    props[N.P.clientSummary] = N.richText(N.MARKER + ' 샘플=' + input.field + linkTail(linkPage));
    await N.updatePage(linkPage.id, props);
    return N.send(res, 200, { ok: true, client_page_id: linkPage.id, created_client: false, linked_client: true, created_tasks: 0, skipped_tasks: 0 });
  }
  if (input.field) {
    const again = clientPages.find(function (p) { return N.pageTitle(p) === input.name && N.mapClientPage(p).sample_field === input.field; });
    if (again && !input.force) return N.send(res, 200, { ok: true, client_page_id: again.id, created_client: false, created_tasks: 0, skipped_tasks: 0 });
    const props = {};
    props[N.P.clientName] = N.titleProp(input.name);
    props[N.P.clientMonthly] = N.numberProp(input.monthly_count);
    props[N.P.clientCheckStatus] = N.selectProp('테스트 진행');
    props[N.P.clientSummary] = N.richText(N.MARKER + ' 샘플=' + input.field);
    const made = await N.createPage('client', props);
    return N.send(res, 200, { ok: true, client_page_id: made.id, created_client: true, created_tasks: 0, skipped_tasks: 0 });
  }

  // 화면의 등록 1단계: 대표님명·계약 기간·월 편수만 적는다. 원고·촬영·업로드 날짜와 릴스는 회차 등록에서 정한다
  if (input.client_only) {
    if (existingClient && !linkPage) return N.send(res, 200, { ok: true, client_page_id: existingClient.id, created_client: false, already: true, created_tasks: 0, skipped_tasks: 0 });
    const props = {};
    props[N.P.clientMonthly] = N.numberProp(input.monthly_count);
    props[N.P.clientContractStart] = N.dateProp(cycle.contractStart);
    props[N.P.clientPeriod] = N.richText(cycle.contractStart + ' ~ ' + cycle.contractEnd);
    const was = linkPage ? N.selectName(linkPage.properties && linkPage.properties[N.P.clientCheckStatus]) : '';
    if (!was || was === '계약만료') props[N.P.clientCheckStatus] = N.selectProp('진행 중');
    props[N.P.clientSummary] = N.richText(N.MARKER + ' 월 ' + input.monthly_count + '편 · 기간 ' + cycle.contractStart + '~' + cycle.contractEnd + (linkPage ? linkTail(linkPage) : ''));
    if (linkPage) await N.updatePage(linkPage.id, props);
    else props[N.P.clientName] = N.titleProp(cycle.name);
    const id = linkPage ? linkPage.id : (await N.createPage('client', props)).id;
    return N.send(res, 200, { ok: true, client_page_id: id, created_client: !linkPage, linked_client: !!linkPage, created_tasks: 0, skipped_tasks: 0 });
  }

  // 2) 클라이언트 행 1건 생성(또는 기존 행 재사용)
  let clientPageId;
  let createdClient = false;
  let prevPage = existingClient;
  if (linkPage) {
    // 바꾸기 전 값을 진행 요약에 남기고, 일정 칸만 채운다. 확인 상태는 비었거나 계약만료일 때만 진행 중으로
    const props = N.clientProperties(cycle);
    delete props[N.P.clientName];
    const k = N.selectName(linkPage.properties && linkPage.properties[N.P.clientCheckStatus]);
    if (k && k !== '계약만료') delete props[N.P.clientCheckStatus];
    props[N.P.clientSummary] = N.richText(N.clientSummaryText(cycle) + linkTail(linkPage));
    await N.updatePage(linkPage.id, props);
    clientPageId = linkPage.id;
    prevPage = linkPage;
  } else if (existingClient) {
    clientPageId = existingClient.id;
  } else {
    const created = await N.createPage('client', N.clientProperties(cycle));
    clientPageId = created.id;
    createdClient = true;
  }

  // 3) 업무DB 하위 행 생성 — 키가 이미 있으면 건너뛴다
  const toCreate = [];
  let skippedTasks = 0;
  cycle.reels.forEach(function (reel) {
    reel.tasks.forEach(function (task) {
      if (existingKeys.has(task.key)) {
        skippedTasks += 1;
        return;
      }
      existingKeys.add(task.key);
      toCreate.push(task);
    });
  });

  const createdTaskIds = [];
  const label = toCreate.length ? await L.clientLabel(cycle.name, clientPageId) : { name: '', fresh: false };
  await N.runWithConcurrency(toCreate, label.fresh ? 1 : 3, async function (task) {
    const page = await N.createPage('task', N.cycleTaskProperties(cycle, task, clientPageId, label.name));
    if (page && page.id) createdTaskIds.push(page.id);
  });

  // 4) 클라이언트 행의 '업무 연결'에 새로 만든 업무 행을 연결
  let linkWarning = '';
  if (createdTaskIds.length) {
    try {
      const prevRelations = prevPage ? await allRelationIds(prevPage, N.P.clientTaskLink) : [];
      const merged = [];
      const seen = new Set();
      prevRelations.concat(createdTaskIds).forEach(function (id) {
        const norm = String(id).replace(/-/g, '').toLowerCase();
        if (!seen.has(norm)) {
          seen.add(norm);
          merged.push(id);
        }
      });
      const patch = {};
      patch[N.P.clientTaskLink] = N.relationProp(merged);
      await N.updatePage(clientPageId, patch);
    } catch (e) {
      linkWarning = '업무 연결 관계를 저장하지 못했어요: ' + (e && e.message ? e.message : '');
    }
  }

  return N.send(res, 200, {
    ok: true,
    client_page_id: clientPageId,
    created_client: createdClient,
    linked_client: !!linkPage,
    created_tasks: createdTaskIds.length,
    skipped_tasks: skippedTasks,
    summary: {
      month: cycle.monthTag,
      shoot: cycle.shoot,
      script: cycle.script,
      first_upload: cycle.firstUpload,
      contract_start: cycle.contractStart,
      contract_end: cycle.contractEnd,
      uploads: cycle.reels.map(function (r) { return r.upload; }),
    },
    warning: linkWarning || undefined,
  });
}

function bare(v) { return String(v || '').replace(/-/g, '').toLowerCase(); }
/* 이 대표님의 업무DB 행 중 아직 화면에 보이는 것(rows). 하위 단계 행은 대표님 연결이 비어 있을 수 있어 상위 릴스를 따른다.
   keep: 화면에 있는 다른 대표님의 릴스가 든 회차의 캘린더 표식. 두 대표님이 함께 쓰는 회차도 들어간다 */
async function rowsOf(id) {
  const P = N.P;
  const got = await Promise.all([
    N.queryMarkedPages('task', P.taskRule),
    N.queryPages('task', { property: P.taskClientLink, relation: { contains: id } }),
    N.queryMarkedPages('client', P.clientSummary),
  ]);
  const others = {};
  got[2].forEach(function (p) { if (bare(p.id) !== bare(id)) others[bare(p.id)] = true; });
  // 화면에 있는 다른 대표님과 함께 쓰는 릴스는 그대로 둔다
  function shared(p) { return N.relationIds(p.properties[P.taskClientLink]).some(function (x) { return others[bare(x)]; }); }
  const mine = {};
  got[1].forEach(function (p) { if (!shared(p)) mine[bare(p.id)] = true; });
  return {
    rows: got[0].filter(function (p) {
      return mine[bare(p.id)] || (!shared(p) && mine[bare(N.relationIds(p.properties[P.taskParent])[0])]);
    }),
    // 회차 표식은 생성 키에 있고, 노션에 원래 있던 회차는 대표님 행 ID와 계약 시작일로 만든다(api/_sync.js roundsOf)
    keep: got[0].filter(shared).map(function (p) {
      const m = /^round:[0-9a-f]{32}:\d{4}-\d{2}-\d{2}:/.exec(N.plainRichText(p.properties[P.taskGenKey]));
      if (m) return m[0];
      const here = N.relationIds(p.properties[P.taskClientLink]).some(function (x) { return bare(x) === bare(id); });
      return here ? 'round:' + bare(id) + ':' + N.dateStart(p.properties[P.taskRoundStart]).slice(0, 10) + ':' : '';
    }).filter(Boolean),
  };
}
/* 이 대표님의 앞으로 남은 캘린더 일정을 지운다. 구글이 연결돼 있지 않으면 지울 것도 없다 */
async function clearCalendar(id, keep, until) {
  const cfg = D.driveConfig();
  if (!cfg || !C.REEL_STEPS.some(C.calendarId)) return { removed: 0, left: 0, errors: [] };
  return C.removeLeft(await D.accessToken(cfg, C.SCOPE), 'round:' + bare(id) + ':', keep, until);
}
function unmark(text) {
  const s = text.split(N.MARKER).join('').replace(/[ \t]+\n/g, '\n').trim();
  const parts = [];
  // 노션은 글 한 조각을 2000자까지만 받는다
  for (let i = 0; i < s.length; i += 1900) parts.push({ type: 'text', text: { content: s.slice(i, i + 1900) } });
  return { rich_text: parts };
}

async function handleDelete(req, res) {
  const body = N.readJson(req);
  const queryId = req.query && req.query.id ? String(req.query.id) : '';
  const id = String(queryId || (body && body.id) || '').trim();
  if (!id) return N.send(res, 400, { ok: false, error: '아카이브할 클라이언트 ID가 없어요.' });

  const cfg = N.notionConfig();
  if (!cfg.token) return N.send(res, 503, { ok: false, configured: false, error: N.NOT_CONFIGURED_MSG });

  // 1) 대상이 이 웹 앱에서 등록한 클라이언트인지 확인 (기존 노션 행 보호)
  const clientPage = await N.getPage(id);
  if (!clientPage || clientPage.archived === true || clientPage.in_trash === true) {
    return N.send(res, 404, { ok: false, error: '아카이브할 클라이언트를 찾지 못했어요. 이미 삭제됐을 수 있어요.' });
  }
  const summary = N.plainRichText(clientPage.properties && clientPage.properties[N.P.clientSummary]);
  if (summary.indexOf(N.MARKER) === -1) {
    return N.send(res, 403, {
      ok: false,
      error: '이 웹 앱에서 등록한 클라이언트만 아카이브할 수 있어요. 기존 노션 행은 건드리지 않아요.',
    });
  }

  // 2) 구글 캘린더부터 정리한다. 노션을 먼저 바꾸면 실패했을 때 대표님은 사라지고 일정만 남는다
  const until = Date.now() + 35000;
  const got = await rowsOf(clientPage.id);
  let cal;
  try { cal = await clearCalendar(clientPage.id, got.keep, until); } catch (e) { cal = { removed: 0, errors: [e] }; }
  if (cal.errors.length) return N.send(res, 502, { ok: false, error: '구글 캘린더 일정을 ' + (cal.removed ? '일부만 지웠어요.' : '지우지 못했어요.') + ' 대표님은 아직 남아 있으니 다시 눌러 주세요. (' + (cal.errors[0].status ? cal.errors[0].message : '구글에 연결하지 못했어요.') + ')' });
  if (cal.left) return N.send(res, 200, { ok: true, more: true, what: 'calendar', left: cal.left, events: cal.removed });

  // 3) 업무DB 행은 [웹앱등록] 표시만 뗀다. 원고·날짜·상태·태그는 그대로 둔다(2026-12-31 사용자 결정)
  const rows = got.rows;
  const errors = [];
  let left = rows.length;
  await N.runWithConcurrency(rows, 3, async function (p) {
    if (errors.length || Date.now() > until) return;
    const patch = {};
    patch[N.P.taskRule] = unmark(N.plainRichText(p.properties[N.P.taskRule]));
    try { await N.updatePage(p.id, patch); left -= 1; } catch (e) { errors.push(e); }
  });
  if (errors.length) return N.send(res, 502, { ok: false, error: '일부만 처리했어요. 대표님은 아직 남아 있으니 삭제를 다시 눌러 이어서 해 주세요. (' + errors[0].message + ')' });
  if (left) return N.send(res, 200, { ok: true, more: true, left: left, events: cal.removed });

  // 4) 클라이언트 행은 마지막에 휴지통으로 보낸다. 먼저 보내면 남은 행이 누구 것인지 찾을 수 없다
  await N.archivePage(id);

  return N.send(res, 200, { ok: true, archived_client: id, events: cal.removed });
}

module.exports = async function handler(req, res) {
  const method = (req.method || 'GET').toUpperCase();
  try {
    if (method === 'GET' && req.query && req.query.candidates) return await handleCandidates(req, res);
    if (method === 'POST') return await handlePost(req, res);
    if (method === 'DELETE') return await handleDelete(req, res);
    res.setHeader('Allow', 'GET, POST, DELETE');
    return N.send(res, 405, { ok: false, error: 'GET(?candidates=1)·POST·DELETE 요청만 지원해요.' });
  } catch (err) {
    const mapped = N.errorPayload(err);
    return N.send(res, mapped.status, mapped.payload);
  }
};
