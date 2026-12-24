'use strict';

/**
 * /api/tasks
 * - POST: 단건 할 일을 실제 노션 업무DB에 생성한다.
 *         일정 규칙에 [웹앱등록] 마커, 일정 생성 키에 manual:... 키를 남긴다.
 * - PATCH: 작업 상태를 즉시 업데이트한다. ([웹앱등록] 마커가 있는 업무 행만)
 */

const N = require('./_notion');

async function handlePost(req, res) {
  const body = N.readJson(req);

  const title = String(body.title == null ? '' : body.title).trim();
  if (!title) return N.send(res, 400, { ok: false, error: '할 일 제목을 입력해 주세요.' });
  if (title.length > 120) return N.send(res, 400, { ok: false, error: '할 일 제목은 120자 이내로 입력해 주세요.' });

  const due = String(body.due == null ? '' : body.due).trim();
  if (!N.parseYmd(due)) return N.send(res, 400, { ok: false, error: '마감일을 YYYY-MM-DD 형식으로 입력해 주세요.' });

  const assignee = (String(body.assignee == null ? '' : body.assignee).trim() || '미배정').slice(0, 30);
  const clientIdInput = String(body.client_id == null ? '' : body.client_id).trim();
  const clientNameInput = String(body.client_name == null ? '' : body.client_name).trim();

  const cfg = N.notionConfig();
  if (!cfg.token) return N.send(res, 503, { ok: false, configured: false, error: N.NOT_CONFIGURED_MSG });

  // 대표님은 이 웹 앱이 등록한 [웹앱등록] 클라이언트 중에서만 찾는다
  let clientPage = null;
  if (clientIdInput || (clientNameInput && clientNameInput !== '공통')) {
    const clientPages = await N.queryMarkedPages('client', N.P.clientSummary);
    if (clientIdInput) {
      clientPage = clientPages.find(function (p) { return N.sameId(p.id, clientIdInput); }) || null;
    }
    if (!clientPage && clientNameInput) {
      clientPage = clientPages.find(function (p) { return N.pageTitle(p) === clientNameInput; }) || null;
    }
  }

  const clientNameForMsg = (clientPage && N.pageTitle(clientPage)) || clientNameInput || '공통';
  const genKey = 'manual:' + clientNameForMsg + ':' + N.stampKst(new Date()) + ':' + N.rand4();
  const stage = N.inferStageFromTitle(title);

  const props = N.manualTaskProperties({
    title: title,
    clientPageId: clientPage ? clientPage.id : '',
    due: due,
    assignee: assignee,
    genKey: genKey,
    stage: stage,
  });
  const page = await N.createPage('task', props);
  if (!page || !page.id) throw Object.assign(new Error('노션에 할 일을 만들지 못했어요.'), { status: 502 });

  // 클라이언트의 '업무 연결' 관계에도 추가 (실패해도 할 일 생성은 성공으로 본다)
  if (clientPage) {
    try {
      const prev = N.relationIds(clientPage.properties && clientPage.properties[N.P.clientTaskLink]);
      const merged = [];
      const seen = new Set();
      prev.concat([page.id]).forEach(function (id) {
        const norm = String(id).replace(/-/g, '').toLowerCase();
        if (!seen.has(norm)) {
          seen.add(norm);
          merged.push(id);
        }
      });
      const patch = {};
      patch[N.P.clientTaskLink] = N.relationProp(merged);
      await N.updatePage(clientPage.id, patch);
    } catch (e) {
      // non-fatal
    }
  }

  return N.send(res, 200, {
    ok: true,
    id: page.id,
    notion_url: N.pageUrl(page),
    step: stage.step,
    stage: stage.stage,
    gen_key: genKey,
  });
}

async function handlePatch(req, res) {
  const body = N.readJson(req);
  const id = String(body.id == null ? '' : body.id).trim();
  const status = String(body.status == null ? '' : body.status).trim();
  if (!id) return N.send(res, 400, { ok: false, error: '업데이트할 할 일 ID가 없어요.' });
  if (N.STATUSES.indexOf(status) === -1) {
    return N.send(res, 400, { ok: false, error: '작업 상태는 대기·진행 중·검토 요청·수정 중·완료 중 하나여야 해요.' });
  }

  const cfg = N.notionConfig();
  if (!cfg.token) return N.send(res, 503, { ok: false, configured: false, error: N.NOT_CONFIGURED_MSG });

  // 이 웹 앱이 만든 [웹앱등록] 업무 행인지 확인 — 기존 노션 행은 절대 수정하지 않는다
  const page = await N.getPage(id);
  if (!page || page.archived === true || page.in_trash === true) {
    return N.send(res, 404, { ok: false, error: '해당 할 일을 찾지 못했어요. 이미 아카이브됐을 수 있어요.' });
  }
  const rule = N.plainRichText(page.properties && page.properties[N.P.taskRule]);
  if (rule.indexOf(N.MARKER) === -1) {
    return N.send(res, 403, {
      ok: false,
      error: '이 웹 앱에서 만든 할 일만 상태를 바꿀 수 있어요. 기존 노션 행은 건드리지 않아요.',
    });
  }

  const patch = {};
  patch[N.P.taskStatus] = N.selectProp(status);
  await N.updatePage(id, patch);

  return N.send(res, 200, { ok: true, id: id, status: status });
}

module.exports = async function handler(req, res) {
  const method = (req.method || 'GET').toUpperCase();
  try {
    if (method === 'POST') return await handlePost(req, res);
    if (method === 'PATCH') return await handlePatch(req, res);
    res.setHeader('Allow', 'POST, PATCH');
    return N.send(res, 405, { ok: false, error: 'POST·PATCH 요청만 지원해요.' });
  } catch (err) {
    const mapped = N.errorPayload(err);
    return N.send(res, mapped.status, mapped.payload);
  }
};
