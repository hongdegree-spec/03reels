'use strict';

/**
 * 홍프로듀싱 스케줄·할일 — 노션 REST API 헬퍼 (외부 npm 패키지 0개, Node.js 18+ 기본 fetch 사용)
 *
 * - 기본 API 버전: 2022-06-28 → /v1/databases/{database_id}/query, parent: { database_id }
 * - 선택: NOTION_API_VERSION=2025-09-03 → /v1/data_sources/{data_source_id}/query, parent: { type:'data_source_id', data_source_id }
 * - 기존 노션 행은 절대 건드리지 않는다. 이 웹 앱이 만든 행에만 [웹앱등록] 마커를 남기고,
 *   조회·수정·아카이브도 마커가 있는 행으로만 제한한다.
 */

const NOTION_BASE = 'https://api.notion.com/v1';
const MARKER = '[웹앱등록]';
const DEFAULT_API_VERSION = '2022-06-28';

// 확정된 실제 노션 DB ID (환경변수로 덮어쓸 수 있음 — 값을 추측하지 않는다)
const DEFAULT_CLIENT_DB_ID = '82f20f4a-1e7b-4e1f-aaaa-10ff4999daf5';
const DEFAULT_CLIENT_DS_ID = 'b22637f2-3b81-4d27-b870-c09e1c6caf6c';
const DEFAULT_TASK_DB_ID = '8d7c8437-4a4c-46eb-9c50-226332a1909f';
const DEFAULT_TASK_DS_ID = '4df6c23c-12cb-4894-80c3-72fc4b448a95';

// 실제 노션 속성명 (스키마에서 확인된 이름 그대로)
const P = {
  // 클라이언트 DB
  clientName: '클라이언트명', // title
  clientMonthly: '월 진행 수량', // number
  clientFirstUpload: '첫 업로드 가능일', // date
  clientScriptDate: '원고작성일', // date
  clientShootDate: '촬영일', // date
  clientContractStart: '계약 시작일', // date
  clientCheckStatus: '확인 상태', // select
  clientPeriod: '이번 제작기간', // rich_text
  clientSummary: '진행 요약', // rich_text  ← [웹앱등록] 마커
  clientTaskLink: '업무 연결', // relation
  clientFolder: '드라이브 폴더', // url (읽기 전용)
  clientPrice: '결제금액', // number (회차 1개의 정산 금액)
  // 업무DB
  taskTitle: '작업명', // title
  taskClientLink: '클라이언트 연결', // relation
  taskStatus: '작업 상태', // select
  taskDue: '마감일', // date
  taskGenKey: '일정 생성 키', // rich_text
  taskRule: '일정 규칙', // rich_text  ← [웹앱등록] 마커
  taskGoal: '기간 목표 수량', // number
  // 업무DB — 회차 표기용. 연장 등록(api/extend.js)으로 새 행을 만들 때만 쓰고, 기존 행의 값은 바꾸지 않는다
  taskParent: '상위 항목', // relation (릴스 상위 행)
  taskRound: '계약 회차', // select
  taskRoundOrder: '계약 순번', // number
  taskRoundStart: '계약 시작일', // date
  taskRoundEnd: '계약 마감일', // date
  taskTopic: '콘텐츠', // rich_text
  taskClientName: '클라이언트', // select
  taskEditor: '편집자', // rich_text
  taskPeople: '담당자', // people (노션에 초대된 멤버·게스트)
  taskResult: '결과 링크', // url (폴더 주소일 때만 쓴다)
  taskSample: '샘플 분야', // select (여러 대표님이 골라 쓰는 공통 샘플 원고의 분야. api/_samples.js)
  taskField: '분야', // multi_select (연장 등록 때 직전 회차 값을 이어 쓴다)
};

const RENAME_MARK = '이름변경=';  // 이름을 바꾸는 동안만 적어 두는 기록. 항상 맨 뒤에 둔다 (api/_rename.js)
const LINK_MARK = '연동=기존행';  // 노션에 원래 있던 클라이언트 행을 불러와 연결했다. 삭제하면 행은 남기고 연결만 푼다

// 담당자는 정하기 전까지 미배정이다. 특정인을 자동으로 넣지 않는다 (schedule-system/docs/02 6절)
const NOBODY = '미배정';
const STEPS = [
  { key: 'script', stage: '원고작성', short: '원고', assignee: NOBODY },
  { key: 'shoot', stage: '촬영', short: '촬영', assignee: NOBODY },
  { key: 'edit', stage: '편집디렉팅', short: '편집', assignee: NOBODY },
  { key: 'upload', stage: '업로드', short: '업로드', assignee: NOBODY },
];
const STEP_BY_KEY = {};
const STEP_BY_LABEL = {};
STEPS.forEach(function (s) {
  STEP_BY_KEY[s.key] = s;
  STEP_BY_LABEL[s.stage] = s.key;
});
STEP_BY_LABEL['원고'] = 'script';
STEP_BY_LABEL['편집'] = 'edit';
STEP_BY_LABEL['기타'] = 'etc';
STEP_BY_LABEL['단건'] = 'etc';

const CADENCES = { weekly: '주 1회', twice_weekly: '주 2회', biweekly: '격주' };
const STATUSES = ['대기', '진행 중', '검토 요청', '수정 중', '완료'];
const NOT_CONFIGURED_MSG =
  '노션 토큰(NOTION_TOKEN)이 아직 설정되지 않았어요. Vercel 프로젝트의 환경변수에 NOTION_TOKEN을 넣고 다시 배포해 주세요.';

/* ------------------------------------------------------------------ */
/* 설정                                                                */
/* ------------------------------------------------------------------ */

function notionConfig() {
  const env = (typeof process !== 'undefined' && process.env) || {};
  const version = String(env.NOTION_API_VERSION || DEFAULT_API_VERSION).trim() || DEFAULT_API_VERSION;
  const usesDataSources = version >= '2025-09-03';
  return {
    token: String(env.NOTION_TOKEN || '').trim(),
    version: version,
    usesDataSources: usesDataSources,
    clientDbId: String(env.NOTION_CLIENT_DB_ID || DEFAULT_CLIENT_DB_ID).trim(),
    clientDsId: String(env.NOTION_CLIENT_DATA_SOURCE_ID || DEFAULT_CLIENT_DS_ID).trim(),
    taskDbId: String(env.NOTION_TASK_DB_ID || DEFAULT_TASK_DB_ID).trim(),
    taskDsId: String(env.NOTION_TASK_DATA_SOURCE_ID || DEFAULT_TASK_DS_ID).trim(),
  };
}

function targetInfo(kind) {
  const cfg = notionConfig();
  if (kind === 'client') {
    if (cfg.usesDataSources) {
      return {
        endpoint: '/data_sources/' + cfg.clientDsId + '/query',
        parent: { type: 'data_source_id', data_source_id: cfg.clientDsId },
      };
    }
    return {
      endpoint: '/databases/' + cfg.clientDbId + '/query',
      parent: { database_id: cfg.clientDbId },
    };
  }
  if (cfg.usesDataSources) {
    return {
      endpoint: '/data_sources/' + cfg.taskDsId + '/query',
      parent: { type: 'data_source_id', data_source_id: cfg.taskDsId },
    };
  }
  return {
    endpoint: '/databases/' + cfg.taskDbId + '/query',
    parent: { database_id: cfg.taskDbId },
  };
}

/* ------------------------------------------------------------------ */
/* HTTP / 에러                                                          */
/* ------------------------------------------------------------------ */

function sleep(ms) {
  return new Promise(function (resolve) {
    setTimeout(resolve, ms);
  });
}

async function toNotionError(resp) {
  let body = null;
  try {
    body = await resp.json();
  } catch (e) {
    body = null;
  }
  const code = (body && body.code) || '';
  const message = (body && body.message) || '';
  const status = resp.status;
  let ko;
  if (status === 401 || code === 'unauthorized') {
    ko = '노션 토큰(NOTION_TOKEN)이 올바르지 않거나 만료됐어요. Vercel 환경변수의 토큰을 다시 확인해 주세요.';
  } else if (status === 403 || code === 'restricted_resource') {
    ko = '이 노션 DB에 통합(Integration) 접근 권한이 없어요. 노션에서 클라이언트 DB·업무DB 페이지에 통합을 연결해 주세요.';
  } else if (status === 404 || code === 'object_not_found') {
    ko = '노션 DB를 찾지 못했어요. DB ID와 통합 연결 상태를 확인해 주세요.';
  } else if (status === 429 || code === 'rate_limited') {
    ko = '노션 요청이 잠시 제한됐어요. 잠시 후 다시 시도해 주세요.';
  } else if (status === 400 || code === 'validation_error') {
    ko = '노션에 보낸 값이 올바르지 않아요' + (message ? ' (' + message + ')' : '') + '.';
  } else {
    ko = '노션 API 오류가 발생했어요 (HTTP ' + status + (code ? ', ' + code : '') + ').';
  }
  const err = new Error(ko);
  err.status = status;
  err.code = code || 'notion_error';
  err.notionMessage = message;
  return err;
}

async function notionRequest(path, options) {
  const opts = options || {};
  const cfg = notionConfig();
  if (!cfg.token) {
    const err = new Error(NOT_CONFIGURED_MSG);
    err.code = 'not_configured';
    err.status = 503;
    throw err;
  }
  const url = NOTION_BASE + path;
  const headers = {
    Authorization: 'Bearer ' + cfg.token,
    'Notion-Version': cfg.version,
    Accept: 'application/json',
  };
  const init = { method: opts.method || 'GET', headers: headers };
  if (opts.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }

  let lastErr = null;
  for (let attempt = 0; attempt < 3; attempt += 1) {
    let resp;
    try {
      resp = await fetch(url, init);
    } catch (e) {
      lastErr = new Error('노션 서버에 연결하지 못했어요. 네트워크 상태를 확인하고 다시 시도해 주세요.');
      lastErr.status = 502;
      lastErr.code = 'network_error';
      if (attempt < 2) {
        await sleep(500 * (attempt + 1));
        continue;
      }
      throw lastErr;
    }

    if (resp.status === 429 || resp.status === 502 || resp.status === 503 || resp.status === 504) {
      lastErr = await toNotionError(resp);
      if (attempt < 2) {
        let retryAfter = 0;
        try {
          retryAfter = Number(resp.headers && resp.headers.get ? resp.headers.get('retry-after') : 0) || 0;
        } catch (e) {
          retryAfter = 0;
        }
        const waitMs = Math.min(4000, retryAfter > 0 ? retryAfter * 1000 : 600 * (attempt + 1));
        await sleep(waitMs);
        continue;
      }
      throw lastErr;
    }

    if (!resp.ok) {
      throw await toNotionError(resp);
    }
    if (resp.status === 204) return null;
    const text = await resp.text();
    if (!text) return null;
    try {
      return JSON.parse(text);
    } catch (e) {
      return null;
    }
  }
  throw lastErr || new Error('노션 요청에 실패했어요.');
}

/* ------------------------------------------------------------------ */
/* 날짜 · 영업일 계산 (UTC 기준 순수 날짜 연산)                          */
/* ------------------------------------------------------------------ */

function parseYmd(value) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(value == null ? '' : value).trim());
  if (!m) return null;
  const y = Number(m[1]);
  const mo = Number(m[2]);
  const d = Number(m[3]);
  const dt = new Date(Date.UTC(y, mo - 1, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== mo - 1 || dt.getUTCDate() !== d) return null;
  return dt;
}

function toYmd(dt) {
  if (!dt) return '';
  const y = dt.getUTCFullYear();
  const m = String(dt.getUTCMonth() + 1).padStart(2, '0');
  const d = String(dt.getUTCDate()).padStart(2, '0');
  return y + '-' + m + '-' + d;
}

function addDays(dt, n) {
  const d = new Date(dt.getTime());
  d.setUTCDate(d.getUTCDate() + n);
  return d;
}

function isWeekend(dt) {
  const wd = dt.getUTCDay();
  return wd === 0 || wd === 6;
}

function nextBizDay(dt) {
  let cur = new Date(dt.getTime());
  while (isWeekend(cur)) cur = addDays(cur, 1);
  return cur;
}

function prevBizDay(dt) {
  let cur = new Date(dt.getTime());
  while (isWeekend(cur)) cur = addDays(cur, -1);
  return cur;
}

/** 영업일 이동: delta가 음수면 이전 영업일, 양수면 다음 영업일 */
function bizDayShift(dt, delta) {
  let cur = new Date(dt.getTime());
  let left = Math.abs(delta);
  const step = delta < 0 ? -1 : 1;
  while (left > 0) {
    cur = addDays(cur, step);
    if (!isWeekend(cur)) left -= 1;
  }
  return cur;
}

/** 업로드일 목록: 주기별 간격, 주말이면 다음 월요일로 이동 */
function buildUploadDates(firstDt, count, cadence) {
  const out = [];
  let cur = nextBizDay(firstDt);
  for (let i = 0; i < count; i += 1) {
    out.push(new Date(cur.getTime()));
    let next;
    if (cadence === 'twice_weekly') {
      const wd = cur.getUTCDay(); // 1(월)~5(금)
      next = addDays(cur, wd >= 1 && wd <= 3 ? 3 : 4);
    } else if (cadence === 'biweekly') {
      next = addDays(cur, 14);
    } else {
      next = addDays(cur, 7);
    }
    cur = nextBizDay(next);
  }
  return out;
}

/* ------------------------------------------------------------------ */
/* 계약 시작일 기준 한 달 (2026-12-31 사용자 결정: 계약 시작일부터 한 달로 진행)  */
/* index.html의 monthPlan(다음 회차 시작 창)과 같은 규칙이다                  */
/* ------------------------------------------------------------------ */

// 자동으로 날짜를 잡을 때 피하는 공휴일(대체공휴일 포함). public/index.html HOLIDAYS와 같게 유지한다
const HOLIDAYS = ['2026-12-25', '2027-01-01', '2027-02-08', '2027-02-09', '2027-03-01', '2027-05-03', '2027-05-05', '2027-05-13', '2027-07-19', '2027-08-16', '2027-09-14', '2027-09-15', '2027-09-16', '2027-10-04', '2027-10-11', '2027-12-27'];
const SHOOT_WITHIN = 9;  // 계약 시작일 + 9일 안에 촬영한다

function ymdPlus(ymd, n) { return toYmd(addDays(parseYmd(ymd), n)); }
function offDay(ymd) { return isWeekend(parseYmd(ymd)) || HOLIDAYS.indexOf(ymd) !== -1; }
/** n이 없으면 쉬는 날일 때만 step 방향으로 옮기고, 있으면 영업일로 n일 옮긴다 */
function workday(ymd, step, n) {
  let d = ymd;
  let left = n || 0;
  while (left || offDay(d)) {
    d = ymdPlus(d, step);
    if (left && !offDay(d)) left -= 1;
  }
  return d;
}
/** 직접 고른 종료일이 잘못됐으면 까닭, 괜찮으면 ''. index.html periodBad와 같은 규칙(다음 회차 시작 창과 같다) */
const PERIOD_MAX = 62;
function periodBad(start, end) {
  if (end <= start) return '종료일은 시작일보다 뒤여야 해요.';
  const n = Math.round((parseYmd(end).getTime() - parseYmd(start).getTime()) / 86400000);
  return n > PERIOD_MAX ? '회차 기간은 두 달까지만 정할 수 있어요.' : '';
}
/** 시작일부터 한 달의 마지막 날 (11/20 → 12/19) */
function monthEndYmd(start) {
  const d = parseYmd(start);
  const y = d.getUTCFullYear();
  const m = d.getUTCMonth() + 1;
  const last = new Date(Date.UTC(y, m + 1, 0)).getUTCDate();
  return toYmd(addDays(new Date(Date.UTC(y, m, Math.min(d.getUTCDate(), last))), -1));
}
/**
 * 계약 시작일로 회차 일정을 잡는다
 * - 기간 = 시작일 ~ 한 달 뒤 전날. 종료일(endTyped)을 직접 골랐으면 그날까지
 * - 원고 = 시작일 + 3일(쉬는 날이면 그 전 평일). 늦게 등록했으면 오늘 기준
 * - 촬영 = 시작일 + 9일(쉬는 날이면 그 전 평일). 직접 고른 촬영일이 있으면 그 날
 * - 첫 업로드 = 촬영 + 3영업일. 나머지는 첫 업로드부터 기간 끝까지의 평일을 편수로 나눈 날짜
 *   (schedule-system/docs/05 3-3, D-2를 2026-12-31 이 방식으로 통일)
 */
function planMonth(start, count, shootTyped, today, endTyped) {
  const end = endTyped || monthEndYmd(start);
  const from = start < today && today < end ? today : start;
  let script = workday(ymdPlus(from, 3), -1);
  if (script <= from) script = workday(ymdPlus(from, 1), 1);
  const last = workday(ymdPlus(start, SHOOT_WITHIN), -1);
  if (last > from && script >= last) script = workday(last, -1, 1);
  if (script < from) script = from;
  let shoot = last > from ? last : workday(script, 1, 1);
  if (shootTyped) {
    shoot = shootTyped;
    if (script >= shoot) script = workday(shoot, -1, 1);
  }
  const first = workday(shoot, 1, 3);
  const all = [];
  for (let d = first; d <= end || !all.length; d = workday(d, 1, 1)) all.push(d);
  const uploads = [];
  for (let i = 0; i < count; i += 1) uploads.push(all[Math.floor(i * all.length / count)]);
  const edits = uploads.map(function (up) {
    let e = workday(up, -1, 2);
    if (e < shoot) e = workday(shoot, 1, 2);
    return e;
  });
  return { start: start, end: end, script: script, shoot: shoot, uploads: uploads, edits: edits };
}

/* ------------------------------------------------------------------ */
/* 일정 생성 규칙                                                        */
/* ------------------------------------------------------------------ */

/**
 * 한 달 사이클 계산
 * - 원고 = 촬영 -4영업일
 * - 촬영 = 첫 업로드 -5영업일 (직접 입력한 촬영일이 있으면 그 날짜)
 * - 편집 = 업로드 -2영업일 (촬영보다 앞서면 촬영 +2영업일)
 * - 업로드 = 주기별(주 1회 7일, 주 2회 3~4일, 격주 14일), 주말이면 다음 월요일
 * - 키 = cycle:{name}:{YYYY-MM}:{NN}:{step}
 */
function buildCycle(input) {
  if (input && parseYmd(input.contract_start)) return buildMonthCycle(input);
  const name = String(input && input.name ? input.name : '').trim();
  const firstParsed = parseYmd(input && input.first_upload) || parseYmd('2027-01-19');
  let monthly = Number(input && input.monthly_count);
  if (!isFinite(monthly) || !monthly) monthly = 4;
  monthly = Math.min(99, Math.max(1, Math.round(monthly)));
  const cadence = input && CADENCES[input.cadence] ? input.cadence : 'weekly';

  const uploads = buildUploadDates(firstParsed, monthly, cadence);
  const shootParsed = parseYmd(input && input.shoot_date);
  const shoot = shootParsed || bizDayShift(firstParsed, -5);
  const script = bizDayShift(shoot, -4);
  const monthTag = toYmd(uploads[0]).slice(0, 7);

  const reels = uploads.map(function (up, i) {
    let edit = bizDayShift(up, -2);
    if (edit.getTime() < shoot.getTime()) edit = bizDayShift(shoot, 2);
    const idx = String(i + 1).padStart(2, '0');
    const tasks = STEPS.map(function (st) {
      let due;
      if (st.key === 'script') due = script;
      else if (st.key === 'shoot') due = shoot;
      else if (st.key === 'edit') due = edit;
      else due = up;
      return {
        key: 'cycle:' + name + ':' + monthTag + ':' + idx + ':' + st.key,
        step: st.key,
        stage: st.stage,
        short: st.short,
        assignee: st.assignee,
        due: toYmd(due),
        no: idx,
        index: i + 1,
      };
    });
    return { index: i + 1, no: idx, upload: toYmd(up), tasks: tasks };
  });

  return {
    name: name,
    monthlyCount: monthly,
    cadence: cadence,
    cadenceLabel: CADENCES[cadence],
    firstUpload: toYmd(uploads[0]),
    requestedFirstUpload: toYmd(firstParsed),
    shoot: toYmd(shoot),
    script: toYmd(script),
    monthTag: monthTag,
    contractStart: toYmd(script),
    contractEnd: toYmd(uploads[uploads.length - 1]),
    reels: reels,
  };
}

/** 계약 시작일 기준 회차(기본 한 달, 종료일을 고르면 그날까지). 키·반환 모양은 buildCycle과 같다(월 태그는 계약 시작일의 달) */
function buildMonthCycle(input) {
  const name = String(input && input.name ? input.name : '').trim();
  let monthly = Number(input && input.monthly_count);
  if (!isFinite(monthly) || !monthly) monthly = 4;
  monthly = Math.min(99, Math.max(1, Math.round(monthly)));
  const start = toYmd(parseYmd(input.contract_start));
  const typed = parseYmd(input && input.shoot_date) ? toYmd(parseYmd(input.shoot_date)) : '';
  const endTyped = parseYmd(input && input.contract_end) ? toYmd(parseYmd(input.contract_end)) : '';
  const plan = planMonth(start, monthly, typed, input.today || todayKst(), endTyped);
  const monthTag = start.slice(0, 7);
  const reels = plan.uploads.map(function (up, i) {
    const idx = String(i + 1).padStart(2, '0');
    const tasks = STEPS.map(function (st) {
      const due = st.key === 'script' ? plan.script : st.key === 'shoot' ? plan.shoot : st.key === 'edit' ? plan.edits[i] : up;
      return { key: 'cycle:' + name + ':' + monthTag + ':' + idx + ':' + st.key, step: st.key, stage: st.stage, short: st.short, assignee: st.assignee, due: due, no: idx, index: i + 1 };
    });
    return { index: i + 1, no: idx, upload: up, tasks: tasks };
  });
  return {
    name: name,
    monthlyCount: monthly,
    cadence: 'even',
    cadenceLabel: '기간 안에 고르게',
    firstUpload: plan.uploads[0],
    requestedFirstUpload: plan.uploads[0],
    shoot: plan.shoot,
    script: plan.script,
    monthTag: monthTag,
    contractStart: start,
    contractEnd: plan.end,
    rule: (plan.end === monthEndYmd(start) ? '계약 시작일부터 한 달' : '계약 시작일부터 고른 종료일까지') + '/원고=시작+3일/촬영=시작+' + SHOOT_WITHIN + '일까지/업로드=촬영+3영업일부터 기간 끝까지 고르게(쉬는 날 피함)',
    reels: reels,
  };
}

function buildCycleRuleText(cycle) {
  return (
    MARKER +
    ' 규칙=원고=촬영-4영업일/촬영=업로드-5영업일/편집=업로드-2영업일/업로드=' +
    cycle.cadenceLabel +
    '(주말→다음 월요일)'
  );
}

function buildCycleTaskRuleText(cycle, task) {
  if (cycle.rule) return MARKER + ' 단계=' + task.stage + ' · 담당자=' + task.assignee + ' · 규칙=' + cycle.rule;
  return (
    MARKER +
    ' 단계=' +
    task.stage +
    ' · 담당자=' +
    task.assignee +
    ' · 규칙=원고=촬영-4영업일/촬영=업로드-5영업일/편집=업로드-2영업일/업로드=' +
    cycle.cadenceLabel +
    '(주말→다음 월요일)'
  );
}

function clientSummaryText(cycle) {
  return (
    MARKER +
    ' 월 ' +
    cycle.monthlyCount +
    '편 · ' +
    cycle.cadenceLabel +
    ' · 첫 업로드 ' +
    cycle.firstUpload +
    ' · 촬영 ' +
    cycle.shoot +
    ' · 기간 ' +
    cycle.contractStart +
    '~' +
    cycle.contractEnd
  );
}

function parseRuleText(text) {
  const s = String(text || '');
  const stepM = /단계\s*=\s*([^·\n]+)/.exec(s);
  const whoM = /담당자\s*=\s*([^·|\n]+)/.exec(s);
  const pickM = /\|\s*w\s*=\s*([^·|\n]+)/.exec(s);
  const ruleM = /규칙\s*=\s*([^\n]+)/.exec(s);
  return {
    stepLabel: stepM ? stepM[1].trim() : '',
    assignee: whoM ? whoM[1].trim() : '',
    picked: pickM ? pickM[1].trim() : '',
    rule: ruleM ? ruleM[1].trim() : '',
  };
}

/** 앱에서 고른 담당자를 '일정 규칙'에 적는다. 다른 내용은 그대로 두고 끝에 |w=담당자만 붙이거나 바꾼다.
 *  미배정이거나 노션 '담당자' 칸에 사람을 넣을 때(person)는 꼬리를 붙이지 않는다 */
function withAssignee(text, name, person) {
  const rest = String(text || '').replace(/\s*\|\s*w\s*=[^·|\n]*/g, '')
    .replace(/(담당자\s*=\s*)[^·|\n]+?(\s*(?:[·|\n]|$))/, function (all, head, tail) { return head + name + tail; });
  return rest + (name !== NOBODY && !person ? '|w=' + name : '');
}

/** 이미 본 편집본의 표시(sig) 목록. 새로 올라온 것과 구분하려고 '일정 규칙' 끝에 |e=표시.표시 로 적는다.
 *  0은 '그때는 편집본이 하나도 없었다'는 뜻이다. 기록이 없으면 null */
function seenEdit(text) {
  const m = /\|\s*e\s*=\s*([\w.-]+)/.exec(String(text || ''));
  return m ? m[1].split('.') : null;
}
function withSeenEdit(text, sigs) {
  const all = Array.from(new Set(sigs.concat(seenEdit(text) || []))).filter(function (s) { return s !== '0'; }).slice(0, 30);
  return String(text || '').replace(/\s*\|\s*e\s*=[^·|\n]*/g, '') + '|e=' + (all.join('.') || '0');
}

/** 편집 피드백을 마친 날. '일정 규칙' 끝에 |f=날짜로 적고, 수정본이 며칠째 없는지 셀 때 쓴다 */
function feedbackAt(text) { return (/\|\s*f\s*=\s*(\d{4}-\d{2}-\d{2})/.exec(String(text || '')) || [])[1] || ''; }
function withFeedback(text, date) { return String(text || '').replace(/\s*\|\s*f\s*=[^·|\n]*/g, '') + '|f=' + date; }

/** 단계가 언제 바뀌었는지의 기록. '일정 규칙' 끝에 |h=s261224.r261226 처럼 적는다.
 *  s 시작(편집은 넘긴 날) · r 검토 요청 · f 수정 중(피드백) · d 완료를 누른 날 · c 사람이 확인한 실제 완료일. 최근 40건만 남긴다 */
const LOG_OF = { '진행 중': 's', '검토 요청': 'r', '수정 중': 'f', '완료': 'd' };
function historyOf(text) {
  const m = /\|\s*h\s*=\s*([\w.]+)/.exec(String(text || ''));
  return (m ? m[1].split('.') : []).filter(function (x) { return /^[srfdc]\d{6}$/.test(x); }).map(function (x) {
    return { k: x[0], d: '20' + x.slice(1, 3) + '-' + x.slice(3, 5) + '-' + x.slice(5) };
  });
}
function writeLog(text, list) {
  const rest = String(text || '').replace(/\s*\|\s*h\s*=[^·|\n]*/g, '');
  return rest + (list.length ? '|h=' + list.slice(-40).map(function (x) { return x.k + x.d.slice(2).replace(/-/g, ''); }).join('.') : '');
}
function withLog(text, status, date) {
  const list = historyOf(text);
  const last = list[list.length - 1];
  const k = LOG_OF[status];
  if (!k || (last && last.k === k && last.d === date)) return String(text || '');
  return writeLog(text, list.concat([{ k: k, d: date }]));
}
/** 앱이 '대기'인 것을 본 날. h= 맨 앞에 w260101로 적는다. 나중에 노션에서 '진행 중'으로 바뀐 것이 보이면 그 사이에 시작했다는 근거가 된다.
 *  이 표시가 없는 '진행 중'은 언제 시작했는지 알 수 없으므로 시작일을 적지 않는다. 상태 기록을 새로 적으면 함께 지워진다 */
function waitSeen(text) { return /\|\s*h\s*=\s*w\d{6}(?![\w])/.test(String(text || '')); }
function withWait(text, date) { return writeLog(text, [{ k: 'w', d: date }].concat(historyOf(text))); }
function withoutWait(text) { return waitSeen(text) ? writeLog(text, historyOf(text)) : String(text || ''); }
/** 실제 완료일(2027-01-01 사용자 결정). 완료 기록 바로 뒤에 c260102로 하나만 적는다. 마감일은 예정일로 그대로 둔다.
 *  맨 끝에 있을 때만 지금 완료의 날짜로 본다. 완료를 풀면 함께 뺀다 */
function actualOf(text) {
  const last = historyOf(text).pop();
  return last && last.k === 'c' ? last.d : '';
}
function withActual(text, date) {
  const list = historyOf(text);
  const rest = list.filter(function (x) { return x.k !== 'c'; });
  if (!date && rest.length === list.length) return String(text || '');
  return writeLog(text, date ? rest.concat([{ k: 'c', d: date }]) : rest);
}
/** 되돌리기: 방금 그 상태로 바꾸며 적은 기록만 뺀다 */
function withoutLog(text, status) {
  const list = historyOf(text);
  const last = list[list.length - 1];
  if (!last || last.k !== LOG_OF[status]) return String(text || '');
  const out = writeLog(text, list.slice(0, -1));
  if (last.k !== 'f') return out;
  const before = list.slice(0, -1).filter(function (x) { return x.k === 'f'; }).pop();
  return before ? withFeedback(out, before.d) : out.replace(/\s*\|\s*f\s*=[^·|\n]*/g, '');
}
function todayKst() { return new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10); }

function renameJob(summary) {
  const at = String(summary || '').indexOf(RENAME_MARK);
  if (at < 0) return null;
  try {
    const job = JSON.parse(summary.slice(at + RENAME_MARK.length));
    return job && job.name && job.back && Array.isArray(job.sibs) ? job : null;
  } catch (e) { return null; }
}
function renameRest(summary) {
  const s = String(summary || '');
  const at = s.indexOf(RENAME_MARK);
  return at < 0 ? s : s.slice(0, at).replace(/[\s·]+$/, '');
}

function parseClientSummary(text) {
  const s = String(text || '');
  const cadenceM = /(주 1회|주 2회|격주)/.exec(s);
  const fieldM = /샘플=([^·\n]+)/.exec(s);
  return { cadenceLabel: cadenceM ? cadenceM[1] : '', field: fieldM ? fieldM[1].trim() : '' };
}

function inferStageFromTitle(title) {
  const t = String(title || '');
  if (/(업로드|게시|예약\s*발행|발행)/.test(t)) return { step: 'upload', stage: '업로드' };
  if (/(촬영)/.test(t)) return { step: 'shoot', stage: '촬영' };
  if (/(원고|대본|스크립트|작성)/.test(t)) return { step: 'script', stage: '원고작성' };
  if (/(편집|자막|썸네일|컷|디렉팅|영상)/.test(t)) return { step: 'edit', stage: '편집디렉팅' };
  return { step: 'etc', stage: '기타' };
}

/* ------------------------------------------------------------------ */
/* 속성 값 읽기 / 쓰기                                                   */
/* ------------------------------------------------------------------ */

function plainRichText(prop) {
  if (!prop) return '';
  const arr = Array.isArray(prop.rich_text) ? prop.rich_text : (prop.type === 'title' && Array.isArray(prop.title) ? prop.title : []);
  return arr
    .map(function (t) {
      if (!t) return '';
      if (typeof t.plain_text === 'string') return t.plain_text;
      if (t.text && typeof t.text.content === 'string') return t.text.content;
      return '';
    })
    .join('');
}

function pageTitle(page) {
  const props = (page && page.properties) || {};
  const keys = Object.keys(props);
  for (let i = 0; i < keys.length; i += 1) {
    const p = props[keys[i]];
    if (p && Array.isArray(p.title)) {
      return p.title
        .map(function (t) {
          return (t && (t.plain_text || (t.text && t.text.content))) || '';
        })
        .join('');
    }
  }
  return '';
}

function dateStart(prop) {
  return prop && prop.date && prop.date.start ? String(prop.date.start) : '';
}

/* 드라이브 폴더 주소만 통과시킨다. 문서·영상 주소나 다른 사이트면 빈 값 */
function folderUrl(prop) {
  const url = String((prop && prop.url) || '').trim();
  return /^https:\/\/drive\.google\.com\/drive\/(u\/\d+\/)?folders\/[\w-]+/.test(url) ? url : '';
}

function selectName(prop) {
  return prop && prop.select && prop.select.name ? String(prop.select.name) : '';
}

function relationIds(prop) {
  if (!prop || !Array.isArray(prop.relation)) return [];
  return prop.relation.map(function (r) {
    return r && r.id ? String(r.id) : '';
  }).filter(Boolean);
}

function pageUrl(page) {
  if (page && page.url) return page.url;
  const id = page && page.id ? String(page.id).replace(/-/g, '') : '';
  return id ? 'https://www.notion.so/' + id : '';
}

function personIds(prop) {
  return prop && Array.isArray(prop.people) ? prop.people.map(function (u) { return u && u.id; }).filter(Boolean) : [];
}
/* 노션 통합에 '사용자 정보 읽기'가 없으면 이름 없이 ID만 온다 */
function personLabel(prop) {
  return prop && Array.isArray(prop.people) ? prop.people.map(function (u) { return (u && u.name) || '이름 확인 안 됨'; }).join(', ') : '';
}
function peopleProp(ids) {
  return { people: ids.map(function (id) { return { object: 'user', id: id }; }) };
}
/* 화면이 보낸 노션 사용자 ID 목록 */
function cleanIds(list) {
  return (Array.isArray(list) ? list : []).filter(function (id) { return /^[0-9a-f]{8}-?([0-9a-f]{4}-?){3}[0-9a-f]{12}$/i.test(String(id)); }).slice(0, 10);
}

/**
 * 담당자로 고를 수 있는 노션 사람. 노션 API의 사용자 목록에는 게스트가 나오지 않아,
 * 업무DB '담당자' 칸에 한 번이라도 들어간 사람을 모은다. 담당자 칸의 이름과 ID만 쓰고 다른 내용은 내보내지 않는다.
 */
async function listPeople() {
  const found = {};
  const pages = await queryPages('task', { property: P.taskPeople, people: { is_not_empty: true } });
  pages.forEach(function (p) {
    ((p.properties && p.properties[P.taskPeople] && p.properties[P.taskPeople].people) || []).forEach(function (u) {
      if (!u || !u.id || u.type === 'bot') return;
      const x = found[u.id] = found[u.id] || { id: u.id, name: '', n: 0 };
      x.name = x.name || u.name || '';
      x.n += 1;
    });
  });
  const list = Object.keys(found).map(function (id) { return found[id]; });
  // 이름이 빠진 사람은 한 번 더 물어본다. 그래도 없으면 화면에서 안내한다
  await runWithConcurrency(list.filter(function (x) { return !x.name; }).slice(0, 10), 3, async function (x) {
    try { x.name = (await notionRequest('/users/' + encodeURIComponent(x.id), { method: 'GET' })).name || ''; } catch (e) { /* 이름 없이 둔다 */ }
  });
  return list.sort(function (a, b) { return b.n - a.n; }).map(function (x) { return { id: x.id, name: x.name }; });
}

/* 자주 맡긴 순서대로 놓은 편집자 이름. 업무DB '편집자' 칸에서 이름만 모은다 */
async function listEditors() {
  const n = {};
  (await queryPages('task', { property: P.taskEditor, rich_text: { is_not_empty: true } })).forEach(function (p) {
    const name = plainRichText(p.properties && p.properties[P.taskEditor]).trim();
    if (name) n[name] = (n[name] || 0) + 1;
  });
  return Object.keys(n).sort(function (a, b) { return n[b] - n[a] || a.localeCompare(b, 'ko'); });
}

function richText(content) {
  const s = String(content == null ? '' : content).slice(0, 1900);
  return { rich_text: s ? [{ type: 'text', text: { content: s } }] : [] };
}

function titleProp(content) {
  return { title: [{ type: 'text', text: { content: String(content == null ? '' : content).slice(0, 1900) } }] };
}

function selectProp(name) {
  return { select: name ? { name: name } : null };
}

function dateProp(ymd) {
  return { date: ymd ? { start: ymd } : null };
}

function numberProp(n) {
  return { number: typeof n === 'number' && isFinite(n) ? n : null };
}

function relationProp(ids) {
  return { relation: (ids || []).filter(Boolean).map(function (id) { return { id: id }; }) };
}

function clientProperties(cycle) {
  const props = {};
  props[P.clientName] = titleProp(cycle.name);
  props[P.clientMonthly] = numberProp(cycle.monthlyCount);
  props[P.clientFirstUpload] = dateProp(cycle.firstUpload);
  props[P.clientScriptDate] = dateProp(cycle.script);
  props[P.clientShootDate] = dateProp(cycle.shoot);
  props[P.clientContractStart] = dateProp(cycle.contractStart);
  props[P.clientCheckStatus] = selectProp('진행 중');
  props[P.clientPeriod] = richText(cycle.contractStart + ' ~ ' + cycle.contractEnd);
  props[P.clientSummary] = richText(clientSummaryText(cycle));
  return props;
}

function cycleTaskProperties(cycle, task, clientPageId, label) {
  const props = {};
  props[P.taskTitle] = titleProp('릴스' + task.no + ' · ' + task.stage);
  props[P.taskClientLink] = relationProp(clientPageId ? [clientPageId] : []);
  props[P.taskStatus] = selectProp('대기');
  props[P.taskDue] = dateProp(task.due);
  props[P.taskGenKey] = richText(task.key);
  props[P.taskRule] = richText(withWait(buildCycleTaskRuleText(cycle, task), todayKst()));
  props[P.taskGoal] = numberProp(cycle.monthlyCount);
  if (label) props[P.taskClientName] = selectProp(label);
  return props;
}

function manualTaskProperties(input) {
  const stage = input.stage || { stage: '기타' };
  const who = String(input.assignee || '미배정').trim() || '미배정';
  const props = {};
  props[P.taskTitle] = titleProp(input.title);
  props[P.taskClientLink] = relationProp(input.clientPageId ? [input.clientPageId] : []);
  props[P.taskStatus] = selectProp('대기');
  props[P.taskDue] = dateProp(input.due);
  props[P.taskGenKey] = richText(input.genKey);
  if (input.label) props[P.taskClientName] = selectProp(input.label);
  if (input.people && input.people.length) props[P.taskPeople] = peopleProp(input.people);
  const rule = MARKER + ' 단계=' + stage.stage + ' · 담당자=' + who + ' · 규칙=단건추가';
  props[P.taskRule] = richText(STEP_BY_LABEL[stage.stage] ? withWait(rule, todayKst()) : rule);
  return props;
}

/* ------------------------------------------------------------------ */
/* 페이지 조회 / 생성 / 수정 / 아카이브                                   */
/* ------------------------------------------------------------------ */

function sameId(a, b) {
  return String(a || '').replace(/-/g, '').toLowerCase() === String(b || '').replace(/-/g, '').toLowerCase();
}

/* 휴지통이 아닌 행을 조건으로 조회한다. 마커 확인은 부르는 쪽에서 한다 */
async function queryPages(kind, filter) {
  const info = targetInfo(kind);
  const all = [];
  let cursor = null;
  for (let page = 0; page < 20; page += 1) {
    const body = { page_size: 100, filter: filter };
    if (cursor) body.start_cursor = cursor;
    const res = await notionRequest(info.endpoint, { method: 'POST', body: body });
    const results = res && Array.isArray(res.results) ? res.results : [];
    for (let i = 0; i < results.length; i += 1) all.push(results[i]);
    if (res && res.has_more && res.next_cursor) {
      cursor = res.next_cursor;
    } else {
      break;
    }
  }
  return all.filter(function (p) { return p && p.archived !== true && p.in_trash !== true; });
}

function hasMarker(page, markerProp) {
  return plainRichText(((page && page.properties) || {})[markerProp]).indexOf(MARKER) !== -1;
}

/**
 * 마커가 들어간 행만 조회한다.
 * - 1차: 노션 query filter(rich_text contains '[웹앱등록]')
 * - 2차: 응답을 JS에서 한 번 더 확인(마커 없는 행·휴지통 행 제외)
 */
async function queryMarkedPages(kind, markerProp) {
  const pages = await queryPages(kind, { property: markerProp, rich_text: { contains: MARKER } });
  return pages.filter(function (p) { return hasMarker(p, markerProp); });
}

async function createPage(kind, properties) {
  const info = targetInfo(kind);
  return notionRequest('/pages', { method: 'POST', body: { parent: info.parent, properties: properties } });
}

async function getPage(pageId) {
  return notionRequest('/pages/' + encodeURIComponent(pageId), { method: 'GET' });
}

async function updatePage(pageId, properties) {
  return notionRequest('/pages/' + encodeURIComponent(pageId), { method: 'PATCH', body: { properties: properties } });
}

async function archivePage(pageId) {
  const cfg = notionConfig();
  const body = cfg.usesDataSources ? { in_trash: true } : { archived: true };
  return notionRequest('/pages/' + encodeURIComponent(pageId), { method: 'PATCH', body: body });
}

/* ------------------------------------------------------------------ */
/* 상태(State) 변환                                                      */
/* ------------------------------------------------------------------ */

/* 회차 1개의 정산 금액. 적혀 있지 않으면 null */
function priceOf(p) {
  const x = p.properties && p.properties[P.clientPrice];
  return x && typeof x.number === 'number' ? x.number : null;
}
/* 정산 기록 행에 적어 둔 금액. 금액을 바꿔도 지난 회차의 기록은 그대로다 */
function amountOf(ruleText) {
  const m = /금액=(\d+)/.exec(ruleText);
  return m ? Number(m[1]) : null;
}

function mapClientPage(p) {
  const props = p.properties || {};
  const summaryText = plainRichText(props[P.clientSummary]);
  const parsed = parseClientSummary(summaryText);
  const monthlyProp = props[P.clientMonthly];
  return {
    id: p.id,
    name: pageTitle(p) || '이름 없음',
    monthly_count: monthlyProp && typeof monthlyProp.number === 'number' ? monthlyProp.number : null,
    first_upload: dateStart(props[P.clientFirstUpload]),
    script_date: dateStart(props[P.clientScriptDate]),
    shoot_date: dateStart(props[P.clientShootDate]),
    contract_start: dateStart(props[P.clientContractStart]),
    price: priceOf(p),
    period: plainRichText(props[P.clientPeriod]),
    check_status: selectName(props[P.clientCheckStatus]),
    summary: summaryText,
    cadence_label: parsed.cadenceLabel,
    sample_field: parsed.field,
    folder_url: folderUrl(props[P.clientFolder]),
    notion_url: pageUrl(p),
    created_time: p.created_time || '',
    linked: summaryText.indexOf(LINK_MARK) !== -1,
    renaming: (function (j) { return j ? { to: j.name, back: j.back } : null; })(renameJob(summaryText)),
  };
}

/** 릴스 하위 행의 작업명(`원고작성`, `릴스19_촬영` 등)에서 단계를 읽는다. */
function stepFromChildTitle(title) {
  const m = /^(?:릴스\s*\d*\s*_?\s*)?(원고|촬영|편집|업로드)/.exec(String(title || '').trim());
  return m ? STEP_BY_LABEL[m[1]] || '' : '';
}

/* 제목에 릴스 번호가 있는지. 테스트 릴스는 번호가 모두 00이라 숫자 0과 ‘번호 없음’을 구분한다(2027-01-01 사용자 결정) */
function isReel(page) { return /^릴스\s*_?\s*\d+/.test(pageTitle(page)); }
/* 회차에 넣으면서 릴스 번호를 바꿨을 때 `일정 규칙`에 남긴 전 번호 */
const WAS_NO = /\n?전번호=(\d+)/;

function mapTaskPage(p, nameById) {
  const props = p.properties || {};
  const ruleText = plainRichText(props[P.taskRule]);
  const genKey = plainRichText(props[P.taskGenKey]);
  const rel = relationIds(props[P.taskClientLink]);
  const clientId = rel.length ? rel[0] : '';
  const meta = parseRuleText(ruleText);
  const parts = genKey.split(':');
  const suffix = parts.length >= 5 ? parts[parts.length - 1] : '';
  const parentIds = relationIds(props[P.taskParent]);
  const childStep = parentIds.length ? stepFromChildTitle(pageTitle(p)) : '';
  let step = '';
  if (STEP_BY_KEY[suffix]) step = suffix;
  else if (STEP_BY_LABEL[meta.stepLabel]) step = STEP_BY_LABEL[meta.stepLabel];
  else if (childStep) step = childStep;
  else step = 'etc';
  const stepDef = STEP_BY_KEY[step] || null;
  const roundOrder = props[P.taskRoundOrder];
  const clientLabel = selectName(props[P.taskClientName]);
  const nameFromKey = genKey.indexOf('cycle:') === 0 && parts.length >= 3 ? parts[1] : '';
  const clientName = (nameById && nameById[clientId]) || clientLabel || nameFromKey || '공통';
  const status = selectName(props[P.taskStatus]) || '대기';
  return {
    id: p.id,
    title: pageTitle(p) || '제목 없음',
    client_id: clientId,
    client_name: clientName,
    status: status,
    due: dateStart(props[P.taskDue]),
    gen_key: genKey,
    step: step,
    stage: stepDef ? stepDef.short : '기타',
    stage_label: stepDef ? stepDef.stage : '기타',
    // 노션 '담당자' 칸의 사람 → 앱에서 이름만 적은 담당자 → 등록할 때 적은 표기 순서로 본다
    assignee: personLabel(props[P.taskPeople]) || meta.picked || meta.assignee || NOBODY,
    assignee_ids: personIds(props[P.taskPeople]),
    is_cycle: genKey.indexOf('cycle:') === 0,
    parent_id: parentIds.length ? parentIds[0] : '',
    round: selectName(props[P.taskRound]),
    round_order: roundOrder && typeof roundOrder.number === 'number' ? roundOrder.number : null,
    round_start: dateStart(props[P.taskRoundStart]),
    round_end: dateStart(props[P.taskRoundEnd]),
    topic: plainRichText(props[P.taskTopic]),
    sample_field: selectName(props[P.taskSample]),
    editor: plainRichText(props[P.taskEditor]),
    folder_url: folderUrl(props[P.taskResult]),
    calendar_linked: /캘린더=등록/.test(ruleText),
    was_no: Number((WAS_NO.exec(ruleText) || [])[1] || 0),
    edit_seen: seenEdit(ruleText),
    feedback_at: feedbackAt(ruleText),
    history: historyOf(ruleText),
    wait_seen: waitSeen(ruleText),
    amount: genKey.indexOf('settle:') === 0 ? amountOf(ruleText) : null,
    notion_url: pageUrl(p),
    created_time: p.created_time || '',
  };
}

/** 계약만료 대표님. 대표님 탭 아래 묶음에 보이고, 할 일 탭에서는 화면이 숨긴다(2026-12-31 사용자 결정) */
function isEndedClient(page) {
  return selectName(page.properties && page.properties[P.clientCheckStatus]).replace(/\s/g, '') === '계약만료';
}
/** 화면에 없는 대표님에게 연결된 할 일을 뺀다. 하위 단계 행은 대표님 연결이 비어 있을 수 있어 상위 릴스를 따른다 */
function onlyShownTasks(tasks, clients) {
  function norm(id) { return String(id || '').replace(/-/g, '').toLowerCase(); }
  const shown = new Set(clients.map(function (c) { return norm(c.id); }));
  const byId = {};
  tasks.forEach(function (t) { byId[norm(t.id)] = t; });
  return tasks.filter(function (t) {
    const id = norm((byId[norm(t.parent_id)] || t).client_id || t.client_id);
    return !id || shown.has(id);
  });
}

async function buildState() {
  const cfg = notionConfig();
  if (!cfg.token) {
    return { ok: true, configured: false, clients: [], tasks: [], fetched_at: new Date().toISOString() };
  }
  const both = await Promise.all([
    queryMarkedPages('client', P.clientSummary),
    queryMarkedPages('task', P.taskRule),
    listPeople().catch(function () { return []; }),
    listEditors().catch(function () { return []; }),
  ]);
  // `진행 요약`에 [웹앱등록]이 있으면 모두 보인다(2026-12-31 사용자 결정)
  const clientPages = both[0];
  const taskPages = both[1];
  const clients = clientPages.map(mapClientPage).sort(function (a, b) {
    return String(a.name).localeCompare(String(b.name), 'ko');
  });
  const nameById = {};
  clients.forEach(function (c) { nameById[c.id] = c.name; });
  const tasks = onlyShownTasks(taskPages.map(function (p) { return mapTaskPage(p, nameById); }), clients);
  tasks.sort(function (a, b) {
    const da = a.due || '9999-12-31';
    const db = b.due || '9999-12-31';
    if (da !== db) return da < db ? -1 : 1;
    return String(a.title).localeCompare(String(b.title), 'ko');
  });
  return { ok: true, configured: true, clients: clients, tasks: tasks, people: both[2], editors: both[3], fetched_at: new Date().toISOString() };
}

/* ------------------------------------------------------------------ */
/* 유틸                                                                */
/* ------------------------------------------------------------------ */

function stampKst(date) {
  const d = new Date(date.getTime() + 9 * 60 * 60 * 1000);
  const p2 = function (n) { return String(n).padStart(2, '0'); };
  return (
    d.getUTCFullYear() +
    p2(d.getUTCMonth() + 1) +
    p2(d.getUTCDate()) +
    p2(d.getUTCHours()) +
    p2(d.getUTCMinutes()) +
    p2(d.getUTCSeconds())
  );
}

function rand4() {
  return Math.random().toString(36).slice(2, 6).padEnd(4, '0');
}

function send(res, status, payload) {
  res.statusCode = status;
  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.setHeader('Cache-Control', 'no-store, max-age=0');
  res.end(JSON.stringify(payload));
}

function readJson(req) {
  let b = req && req.body;
  if (b == null) return {};
  if (typeof b === 'string') {
    try {
      b = JSON.parse(b);
    } catch (e) {
      return {};
    }
  }
  return b && typeof b === 'object' ? b : {};
}

function errorPayload(err) {
  const e = err || {};
  let status = 502;
  if (e.code === 'not_configured') status = 503;
  else if ([400, 401, 403, 404, 409, 429].indexOf(e.status) !== -1) status = e.status;
  return {
    status: status,
    payload: {
      ok: false,
      configured: e.code !== 'not_configured',
      error: e.message || '알 수 없는 오류가 발생했어요.',
    },
  };
}

/** 제한된 동시성으로 비동기 작업 실행 (노션 레이트 리밋 3req/s 대비) */
async function runWithConcurrency(items, limit, worker) {
  let cursor = 0;
  const size = Math.max(1, Math.min(limit || 1, items.length));
  const runners = [];
  for (let k = 0; k < size; k += 1) {
    runners.push(
      (async function () {
        while (cursor < items.length) {
          const idx = cursor;
          cursor += 1;
          await worker(items[idx], idx);
        }
      })()
    );
  }
  await Promise.all(runners);
}

module.exports = {
  WAS_NO: WAS_NO,
  isReel: isReel,
  MARKER: MARKER,
  LINK_MARK: LINK_MARK,
  RENAME_MARK: RENAME_MARK,
  renameJob: renameJob,
  renameRest: renameRest,
  isEndedClient: isEndedClient,
  P: P,
  STEPS: STEPS,
  STEP_BY_KEY: STEP_BY_KEY,
  STEP_BY_LABEL: STEP_BY_LABEL,
  CADENCES: CADENCES,
  STATUSES: STATUSES,
  NOT_CONFIGURED_MSG: NOT_CONFIGURED_MSG,
  notionConfig: notionConfig,
  targetInfo: targetInfo,
  notionRequest: notionRequest,
  parseYmd: parseYmd,
  toYmd: toYmd,
  addDays: addDays,
  nextBizDay: nextBizDay,
  prevBizDay: prevBizDay,
  bizDayShift: bizDayShift,
  buildUploadDates: buildUploadDates,
  planMonth: planMonth,
  monthEndYmd: monthEndYmd,
  periodBad: periodBad,
  buildCycle: buildCycle,
  buildCycleRuleText: buildCycleRuleText,
  buildCycleTaskRuleText: buildCycleTaskRuleText,
  clientSummaryText: clientSummaryText,
  parseRuleText: parseRuleText,
  withAssignee: withAssignee,
  withLog: withLog,
  historyOf: historyOf, withActual: withActual, actualOf: actualOf, withoutLog: withoutLog,
  waitSeen: waitSeen,
  withWait: withWait,
  withoutWait: withoutWait,
  todayKst: todayKst,
  seenEdit: seenEdit,
  withSeenEdit: withSeenEdit,
  withFeedback: withFeedback,
  personIds: personIds,
  peopleProp: peopleProp,
  cleanIds: cleanIds,
  NOBODY: NOBODY,
  parseClientSummary: parseClientSummary,
  inferStageFromTitle: inferStageFromTitle,
  plainRichText: plainRichText,
  pageTitle: pageTitle,
  dateStart: dateStart,
  selectName: selectName,
  relationIds: relationIds,
  pageUrl: pageUrl,
  richText: richText,
  titleProp: titleProp,
  selectProp: selectProp,
  dateProp: dateProp,
  numberProp: numberProp,
  relationProp: relationProp,
  clientProperties: clientProperties,
  cycleTaskProperties: cycleTaskProperties,
  manualTaskProperties: manualTaskProperties,
  sameId: sameId,
  queryPages: queryPages,
  hasMarker: hasMarker,
  folderUrl: folderUrl,
  queryMarkedPages: queryMarkedPages,
  createPage: createPage,
  getPage: getPage,
  updatePage: updatePage,
  priceOf: priceOf,
  amountOf: amountOf,
  archivePage: archivePage,
  mapClientPage: mapClientPage,
  mapTaskPage: mapTaskPage,
  buildState: buildState,
  stampKst: stampKst,
  rand4: rand4,
  send: send,
  readJson: readJson,
  errorPayload: errorPayload,
  runWithConcurrency: runWithConcurrency,
};
