'use strict';

/**
 * /api/tasks
 * - POST: 단건 할 일을 실제 노션 업무DB에 생성한다.
 *         일정 규칙에 [웹앱등록] 마커, 일정 생성 키에 manual:... 키를 남긴다.
 * - PATCH: 작업 상태·마감일·담당자·편집자를 업데이트한다. ([웹앱등록] 마커가 있는 업무 행만)
 */

const N = require('./_notion');
const L = require('./_label');
const F = require('./_folder');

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
    label: clientPage ? (await L.clientLabel(N.pageTitle(clientPage), clientPage.id)).name : '',
    clientPageId: clientPage ? clientPage.id : '',
    due: due,
    assignee: assignee,
    genKey: genKey,
    stage: stage,
    people: N.cleanIds(body.people),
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

/* 노션 날짜 → 비교용 'YYYY-MM-DD HH:MM'(한국 시간). 시간이 없으면 날짜만 */
function dueKey(value) {
  const s = String(value || '');
  if (s.length <= 10) return s;
  const dt = new Date(/(Z|[+-]\d{2}:?\d{2})$/.test(s) ? s : s + '+09:00');
  if (isNaN(dt.getTime())) return s;
  return new Date(dt.getTime() + 9 * 60 * 60 * 1000).toISOString().slice(0, 16).replace('T', ' ');
}

function isMarked(page) {
  return N.plainRichText(page.properties && page.properties[N.P.taskRule]).indexOf(N.MARKER) !== -1;
}

async function saveDue(page, start) {
  if (dueKey(N.dateStart(page.properties && page.properties[N.P.taskDue])) === dueKey(start)) return;
  const patch = {};
  patch[N.P.taskDue] = N.dateProp(start);
  await N.updatePage(page.id, patch);
}

/**
 * 마감일 1건 저장. 고른 행의 마감일만 바꾸고 다른 단계의 날짜는 다시 계산하지 않는다.
 * 업로드일은 상위 릴스 행의 마감일에도 같은 날짜를 넣는다(상위 행 마감일 = 업로드일).
 */
async function handleDue(res, id, body) {
  const due = String(body.due == null ? '' : body.due).trim();
  const time = String(body.time == null ? '' : body.time).trim();
  if (!N.parseYmd(due)) return N.send(res, 400, { ok: false, error: '날짜를 골라 주세요.' });
  if (time && !/^([01]\d|2[0-3]):[0-5]\d$/.test(time)) {
    return N.send(res, 400, { ok: false, error: '시간을 다시 골라 주세요.' });
  }
  const start = time ? due + 'T' + time + ':00+09:00' : due;

  const cfg = N.notionConfig();
  if (!cfg.token) return N.send(res, 503, { ok: false, configured: false, error: N.NOT_CONFIGURED_MSG });

  const page = await N.getPage(id);
  if (!page || page.archived === true || page.in_trash === true) {
    return N.send(res, 404, { ok: false, error: '해당 일정을 찾지 못했어요. 이미 아카이브됐을 수 있어요.' });
  }
  if (!isMarked(page)) {
    return N.send(res, 403, { ok: false, error: '웹 앱에 등록된 할 일만 날짜를 바꿀 수 있어요. 다른 노션 행은 건드리지 않아요.' });
  }
  const task = N.mapTaskPage(page);
  if (task.status === '완료') {
    // 끝난 원고·촬영·업로드는 실제 날짜를 나중에도 적거나 바로잡을 수 있다. 편집은 날짜를 따로 두지 않는다
    const name = { script: '원고가', shoot: '촬영이', upload: '업로드가' }[task.step];
    if (!name) return N.send(res, 409, { ok: false, error: '이미 완료된 단계라 날짜를 바꾸지 않았어요.' });
    if (due > N.todayKst()) return N.send(res, 400, { ok: false, error: name + ' 완료된 릴스예요. 오늘까지의 날짜를 골라 주세요.' });
  }
  const current = dueKey(task.due);
  if (current !== dueKey(body.expected) && current !== dueKey(start)) {
    return N.send(res, 409, { ok: false, error: '그 사이 노션에서 날짜가 바뀌었어요. 새로고침해서 확인해 주세요.' });
  }
  await saveDue(page, start);

  if (task.step === 'upload' && task.parent_id) {
    const parent = await N.getPage(task.parent_id);
    const open = parent && parent.archived !== true && parent.in_trash !== true && isMarked(parent);
    // 끝난 업로드의 날짜를 바로잡은 때는 상위 릴스가 완료여도 같은 날짜로 맞춘다
    if (open && (task.status === '완료' || N.mapTaskPage(parent).status !== '완료')) await saveDue(parent, due);
  }
  return N.send(res, 200, { ok: true, id: id, due: start });
}

/* 실제 완료일로 쓸 날짜인지. 안 되면 까닭을 돌려준다 */
function badActual(date) {
  return !N.parseYmd(date) ? '실제로 한 날짜를 골라 주세요.' : date > N.todayKst() ? '오늘까지의 날짜를 골라 주세요.' : '';
}
/**
 * 실제 완료일 고치기. 완료된 단계의 '일정 규칙' 기록만 바꾸고 마감일(예정일), 상위 릴스, 캘린더는 그대로 둔다.
 * expected: 화면이 알고 있던 실제 완료일
 */
async function handleActual(res, id, body) {
  const date = String(body.actual == null ? '' : body.actual).trim();
  const bad = body.actual === '' ? '' : badActual(date);  // 빈 값은 기록을 처음 적은 것을 되돌릴 때 쓴다
  if (bad) return N.send(res, 400, { ok: false, error: bad });
  const cfg = N.notionConfig();
  if (!cfg.token) return N.send(res, 503, { ok: false, configured: false, error: N.NOT_CONFIGURED_MSG });
  const page = await N.getPage(id);
  if (!page || page.archived === true || page.in_trash === true) {
    return N.send(res, 404, { ok: false, error: '해당 일정을 찾지 못했어요. 이미 아카이브됐을 수 있어요.' });
  }
  if (!isMarked(page)) {
    return N.send(res, 403, { ok: false, error: '웹 앱에 등록된 할 일만 날짜를 바꿀 수 있어요. 다른 노션 행은 건드리지 않아요.' });
  }
  if (N.mapTaskPage(page).status !== '완료') return N.send(res, 409, { ok: false, error: '그 사이 완료가 풀렸어요. 새로고침해서 확인해 주세요.' });
  const rule = N.plainRichText(page.properties[N.P.taskRule]);
  const now = N.actualOf(rule);
  if (now !== date && now !== String(body.expected || '')) return N.send(res, 409, { ok: false, error: '그 사이 날짜가 바뀌었어요. 새로고침해서 확인해 주세요.' });
  const next = N.withActual(rule, date);
  if (now !== date) {
    const patch = {};
    patch[N.P.taskRule] = N.richText(next);
    await N.updatePage(id, patch);
  }
  return N.send(res, 200, { ok: true, id: id, history: N.historyOf(next) });
}

/**
 * 담당자·편집자 저장. 고른 행의 그 칸만 바꾼다. 담당자와 편집자는 서로 채워 주지 않는다.
 * people: 노션 사람을 고르면 '담당자' 칸에 넣고, 이름만 적거나 미배정이면 그 칸을 비워 두 곳이 어긋나지 않게 한다.
 * start: 배정과 동시에 시작한 일이면 '대기'인 행만 '진행 중'으로 바꾼다.
 */
async function handlePeople(res, id, body) {
  const clean = function (v) { return String(v == null ? '' : v).replace(/[·|\n\r]/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 30); };
  const cfg = N.notionConfig();
  if (!cfg.token) return N.send(res, 503, { ok: false, configured: false, error: N.NOT_CONFIGURED_MSG });

  const page = await N.getPage(id);
  if (!page || page.archived === true || page.in_trash === true) {
    return N.send(res, 404, { ok: false, error: '해당 일정을 찾지 못했어요. 이미 아카이브됐을 수 있어요.' });
  }
  if (!isMarked(page)) {
    return N.send(res, 403, { ok: false, error: '웹 앱에 등록된 할 일만 담당자를 바꿀 수 있어요. 다른 노션 행은 건드리지 않아요.' });
  }
  const props = page.properties;
  const task = N.mapTaskPage(page);
  const patch = {};
  let rule = N.plainRichText(props[N.P.taskRule]);
  const before = rule;
  if (body.assignee !== undefined) {
    const ids = N.cleanIds(body.people);
    rule = N.withAssignee(rule, clean(body.assignee) || N.NOBODY, ids.length > 0);
    if (ids.length || N.personIds(props[N.P.taskPeople]).length) patch[N.P.taskPeople] = N.peopleProp(ids);
  }
  if (body.editor !== undefined) {
    if (task.step !== 'edit') return N.send(res, 400, { ok: false, error: '편집자는 편집 단계에만 적을 수 있어요.' });
    patch[N.P.taskEditor] = N.richText(clean(body.editor));
  }
  const status = body.start === true && task.status === '대기' ? '진행 중' : '';
  if (status) {
    patch[N.P.taskStatus] = N.selectProp(status);
    rule = N.withLog(rule, status, N.todayKst());
  }
  if (rule !== before || body.assignee !== undefined) patch[N.P.taskRule] = N.richText(rule);
  await N.updatePage(id, patch);
  return N.send(res, 200, { ok: true, id: id, status: status || task.status });
}

/**
 * 업로드 단계의 상태에 맞춰 상위 릴스의 작업 상태를 바꾼다(2027-01-01 사용자 결정). 바꾼 뒤의 상태를 돌려준다.
 * - 업로드 완료 → 상위 릴스도 완료
 * - 완료를 풀면 → 완료였던 상위 릴스만 누르기 전 상태(was)로. 모르면 진행 중
 * [웹앱등록] 표시가 없는 상위 행은 건드리지 않는다.
 */
async function followUpload(parentId, status, was) {
  const parent = await N.getPage(parentId);
  if (!parent || parent.archived === true || parent.in_trash === true || !isMarked(parent)) return '';
  const now = N.selectName(parent.properties[N.P.taskStatus]) || '대기';
  const want = status === '완료' ? '완료' : now !== '완료' ? now : N.STATUSES.indexOf(was) !== -1 ? was : '진행 중';
  if (want !== now) {
    const patch = {};
    patch[N.P.taskStatus] = N.selectProp(want);
    await N.updatePage(parent.id, patch);
  }
  return want;
}

async function handlePatch(req, res) {
  const body = N.readJson(req);
  const id = String(body.id == null ? '' : body.id).trim();
  if (id && body.due !== undefined) return handleDue(res, id, body);
  if (id && body.actual !== undefined) return handleActual(res, id, body);
  if (id && (body.assignee !== undefined || body.editor !== undefined)) return handlePeople(res, id, body);
  const status = String(body.status == null ? '' : body.status).trim();
  if (!id) return N.send(res, 400, { ok: false, error: '업데이트할 할 일 ID가 없어요.' });
  if (N.STATUSES.indexOf(status) === -1) {
    return N.send(res, 400, { ok: false, error: '작업 상태는 대기·진행 중·검토 요청·수정 중·완료 중 하나여야 해요.' });
  }
  // done: 완료하면서 사람이 확인한 실제 완료일. 없으면 누른 날만 기록에 남고 화면은 등록된 날짜를 그대로 보여 준다
  const done = status === '완료' && body.done !== undefined ? String(body.done).trim() : '';
  const badDone = status === '완료' && body.done !== undefined ? badActual(done) : '';
  if (badDone) return N.send(res, 400, { ok: false, error: badDone });

  const cfg = N.notionConfig();
  if (!cfg.token) return N.send(res, 503, { ok: false, configured: false, error: N.NOT_CONFIGURED_MSG });

  // 이 웹 앱이 만든 [웹앱등록] 업무 행인지 확인 — 기존 노션 행은 절대 수정하지 않는다
  const page = await N.getPage(id);
  if (!page || page.archived === true || page.in_trash === true) {
    return N.send(res, 404, { ok: false, error: '해당 할 일을 찾지 못했어요. 이미 아카이브됐을 수 있어요.' });
  }
  if (!isMarked(page)) {
    return N.send(res, 403, {
      ok: false,
      error: '이 웹 앱에서 만든 할 일만 상태를 바꿀 수 있어요. 기존 노션 행은 건드리지 않아요.',
    });
  }

  const patch = {};
  patch[N.P.taskStatus] = N.selectProp(status);
  // 편집 피드백 완료: 피드백한 날과 그때 있던 편집본을 적어 두고, 그 뒤에 올라온 파일만 수정본으로 본다
  const task = N.mapTaskPage(page);
  const before = N.plainRichText(page.properties[N.P.taskRule]);
  // 상태가 바뀌면 전에 적은 실제 완료일은 뺀다
  const base = status === task.status ? before : N.withActual(before, '');
  let rule = body.undo === true ? N.withoutLog(base, task.status) : (status === task.status ? before : N.withLog(base, status, N.todayKst()));
  if (status === '수정 중' && task.step === 'edit' && body.undo !== true) {
    rule = N.withFeedback(rule, N.todayKst());
    if (Array.isArray(body.seen)) rule = N.withSeenEdit(rule, body.seen.map(String).filter(function (s) { return /^[\w-]{1,60}$/.test(s); }).slice(0, 30));
  }
  if (done) rule = N.withActual(rule, done);
  if (rule !== before) patch[N.P.taskRule] = N.richText(rule);
  await N.updatePage(id, patch);

  const out = { ok: true, id: id, status: status, history: N.historyOf(rule) };
  // 업로드를 완료하면 상위 릴스도 완료로 바꾼다. 실패해도 업로드 완료는 그대로 두고 까닭만 알린다
  if (task.step === 'upload' && task.parent_id) {
    try { out.parent = await followUpload(task.parent_id, status, body.undo === true ? String(body.parent || '') : ''); } catch (e) { out.parent_error = N.errorPayload(e).payload.error || '릴스 전체 상태를 바꾸지 못했어요.'; }
  }
  // 원고를 완료하면 그 릴스의 드라이브 폴더를 만든다. 실패해도 완료는 그대로 두고 까닭만 알린다
  if (task.step === 'script' && status === '완료' && body.undo !== true) {
    try { out.folder = await F.forScript(task.parent_id); } catch (e) { out.folder_error = N.errorPayload(e).payload.error || '드라이브 폴더를 만들지 못했어요.'; }
  }
  return N.send(res, 200, out);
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
