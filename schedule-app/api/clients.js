'use strict';

/**
 * /api/clients
 * - POST: 클라이언트 DB 행 1건 + 업무DB 하위 할 일 N건(편수 × 4단계) 생성.
 *         일정 생성 키(cycle:{name}:{YYYY-MM}:{NN}:{step})가 이미 있으면 건너뛴다 → 중복 0건.
 * - DELETE: 이 웹 앱이 만든 클라이언트(진행 요약에 [웹앱등록])만 업무 행과 함께 archived:true 처리.
 *           기존 노션 행은 절대 건드리지 않는다.
 */

const N = require('./_notion');
const D = require('./_drive');
const S = require('./_samples');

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
  monthly = Math.min(6, Math.max(2, monthly));

  const firstRaw =
    body && body.first_upload != null && String(body.first_upload).trim() !== ''
      ? String(body.first_upload).trim()
      : '2027-01-19';
  if (!N.parseYmd(firstRaw)) return { error: '첫 업로드일을 YYYY-MM-DD 형식으로 입력해 주세요.' };

  let cadence = body && body.cadence != null ? String(body.cadence).trim() : 'weekly';
  if (!N.CADENCES[cadence]) cadence = 'weekly';

  const shootRaw = body && body.shoot_date != null ? String(body.shoot_date).trim() : '';
  if (shootRaw && !N.parseYmd(shootRaw)) return { error: '촬영일을 YYYY-MM-DD 형식으로 입력해 주세요.' };

  return { name: name, monthly_count: monthly, first_upload: firstRaw, cadence: cadence, shoot_date: shootRaw, field: field, force: !!body && body.force === true };
}

async function handlePost(req, res) {
  const body = N.readJson(req);
  const input = normalizeClientInput(body);
  if (input.error) return N.send(res, 400, { ok: false, error: input.error });

  const cfg = N.notionConfig();
  if (!cfg.token) return N.send(res, 503, { ok: false, configured: false, error: N.NOT_CONFIGURED_MSG });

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
      return title === cycle.name && summary.indexOf('첫 업로드 ' + cycle.firstUpload) !== -1;
    }) || null;

  // 같은 대표님이 노션에 이미 있으면 새로 만들기 전에 먼저 알린다. 그래도 만들겠다고 하면(force) 만든다
  if (!existingClient && !input.force) {
    const who = D.bareName(cycle.name);
    const same = who ? (await N.queryPages('client', { property: N.P.clientName, title: { contains: who } })).filter(function (p) { return D.bareName(N.pageTitle(p)) === who; }) : [];
    if (same.length) {
      const reels = await N.queryPages('task', { and: [{ or: same.slice(0, 20).map(function (p) { return { property: N.P.taskClientLink, relation: { contains: p.id } }; }) }, { property: N.P.taskParent, relation: { is_empty: true } }] });
      const n = reels.filter(function (p) { return /^릴스\s*_?\s*\d+/.test(N.pageTitle(p)); }).length;
      return N.send(res, 409, { ok: false, exists: true, error: '노션에 ‘' + who + '’ 대표님이 이미 있어요' + (n ? '(릴스 ' + n + '편)' : '') + '. 새로 만들면 겹쳐요. 그래도 만들려면 한 번 더 눌러 주세요.' });
    }
  }

  // 샘플 원고를 쓰는 테스트 대표님은 대표님 행만 만든다. 릴스는 첫 회차를 시작할 때 샘플에서 고른다
  if (input.field) {
    const again = clientPages.find(function (p) { return N.pageTitle(p) === input.name && N.mapClientPage(p).sample_field === input.field; });
    if (again && !input.force) return N.send(res, 200, { ok: true, client_page_id: again.id, created_client: false, created_tasks: 0, skipped_tasks: 0 });
    const props = {};
    props[N.P.clientName] = N.titleProp(input.name);
    props[N.P.clientMonthly] = N.numberProp(input.monthly_count);
    props[N.P.clientCheckStatus] = N.selectProp('테스트 진행');
    props[N.P.clientSummary] = N.richText(N.MARKER + ' ' + N.SHOW_MARK + ' · 샘플=' + input.field);
    const made = await N.createPage('client', props);
    return N.send(res, 200, { ok: true, client_page_id: made.id, created_client: true, created_tasks: 0, skipped_tasks: 0 });
  }

  // 2) 클라이언트 행 1건 생성(또는 기존 행 재사용)
  let clientPageId;
  let createdClient = false;
  if (existingClient) {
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
  await N.runWithConcurrency(toCreate, 3, async function (task) {
    const page = await N.createPage('task', N.cycleTaskProperties(cycle, task, clientPageId));
    if (page && page.id) createdTaskIds.push(page.id);
  });

  // 4) 클라이언트 행의 '업무 연결'에 새로 만든 업무 행을 연결
  let linkWarning = '';
  if (createdTaskIds.length) {
    try {
      const prevRelations = existingClient
        ? N.relationIds(existingClient.properties && existingClient.properties[N.P.clientTaskLink])
        : [];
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
    created_tasks: createdTaskIds.length,
    skipped_tasks: skippedTasks,
    summary: {
      month: cycle.monthTag,
      shoot: cycle.shoot,
      script: cycle.script,
      first_upload: cycle.firstUpload,
      uploads: cycle.reels.map(function (r) { return r.upload; }),
    },
    warning: linkWarning || undefined,
  });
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

  // 2) 이 클라이언트에 연결된 [웹앱등록] 업무 행만 아카이브
  const taskPages = await N.queryMarkedPages('task', N.P.taskRule);
  const linkedTasks = taskPages.filter(function (p) {
    const ids = N.relationIds(p.properties && p.properties[N.P.taskClientLink]);
    return ids.some(function (rid) { return N.sameId(rid, id); });
  });

  // 샘플 릴스는 지우지 않고 원래 분야로 돌려놓는다. 이미 업로드한 샘플은 다른 릴스처럼 휴지통으로 보낸다
  const back = new Set();
  let returned = 0;
  for (const top of linkedTasks.filter(function (p) { return S.fieldOf(p) && !N.relationIds(p.properties[N.P.taskParent]).length; })) {
    const kids = await N.queryPages('task', { property: N.P.taskParent, relation: { contains: top.id } });
    const posted = N.selectName(top.properties[N.P.taskStatus]) === '완료' ||
      kids.some(function (k) { const t = N.mapTaskPage(k); return t.step === 'upload' && t.status === '완료'; });
    if (posted) continue;
    await S.giveBack(top, kids);
    returned += 1;
    [top].concat(kids).forEach(function (p) { back.add(S.bare(p.id)); });
  }

  const trash = linkedTasks.filter(function (p) { return !back.has(S.bare(p.id)); });
  await N.runWithConcurrency(trash, 3, function (p) { return N.archivePage(p.id); });
  const archivedTasks = trash.length;

  // 3) 클라이언트 행 아카이브(archived: true)
  await N.archivePage(id);

  return N.send(res, 200, { ok: true, archived_client: id, archived_tasks: archivedTasks, returned_samples: returned });
}

module.exports = async function handler(req, res) {
  const method = (req.method || 'GET').toUpperCase();
  try {
    if (method === 'POST') return await handlePost(req, res);
    if (method === 'DELETE') return await handleDelete(req, res);
    res.setHeader('Allow', 'POST, DELETE');
    return N.send(res, 405, { ok: false, error: 'POST·DELETE 요청만 지원해요.' });
  } catch (err) {
    const mapped = N.errorPayload(err);
    return N.send(res, mapped.status, mapped.payload);
  }
};
