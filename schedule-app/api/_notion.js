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
  clientContractEnd: '계약 마감일', // date
  clientContractStartAll: '전체 계약 시작일', // date
  clientContractEndAll: '전체 계약 마감일', // date
  clientDrive: '드라이브 폴더', // url
  clientContractNote: '계약 메모', // rich_text
  clientRoundPlan: '계약 회차 구성', // rich_text
  // 업무DB
  taskTitle: '작업명', // title
  taskClientLink: '클라이언트 연결', // relation
  taskStatus: '작업 상태', // select
  taskDue: '마감일', // date
  taskGenKey: '일정 생성 키', // rich_text
  taskRule: '일정 규칙', // rich_text  ← [웹앱등록] 마커
  taskGoal: '기간 목표 수량', // number
  taskTopic: '콘텐츠', // rich_text
  taskEditor: '편집자', // rich_text
  taskRound: '계약 회차', // select (11월분·12월분·1회차·2회차 …)
  taskContractStart: '계약 시작일', // date
  taskContractEnd: '계약 마감일', // date
  taskSeq: '계약 순번', // number
  taskParent: '상위 항목', // relation
  taskChildren: '하위 항목', // relation
  taskResult: '결과 링크', // url
  taskProgress: '진행 단계', // formula
  taskActualPost: '실제 게시일', // date
  taskPostLink: '게시 링크', // url
};

// 실서버 노출 범위 — 2026-12-29 사용자 지시: "우선 최영수 대표님 클라이언트만 실서버에 보이도록"
// Vercel 환경변수 SCHEDULE_LIVE_CLIENT_NAMES="이름1,이름2"로 넓힐 수 있다.
const DEFAULT_LIVE_CLIENT_NAMES = ['최영수대표님_약사'];

const STEPS = [
  { key: 'script', stage: '원고작성', short: '원고', assignee: '한별작가' },
  { key: 'shoot', stage: '촬영', short: '촬영', assignee: '경은PD' },
  { key: 'edit', stage: '편집디렉팅', short: '편집', assignee: '경은PD' },
  { key: 'upload', stage: '업로드', short: '업로드', assignee: 'sonsuu' },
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

const STEP_ALIASES = { writing: 'script', filming: 'shoot', editing: 'edit', uploading: 'upload' };
const CADENCES = { weekly: '주 1회', twice_weekly: '주 2회', biweekly: '격주' };
const STATUSES = ['대기', '진행 중', '검토 요청', '수정 중', '완료'];
const NOT_CONFIGURED_MSG =
  '노션 토큰(NOTION_TOKEN)이 아직 설정되지 않았어요. Vercel 프로젝트의 환경변수에 NOTION_TOKEN을 넣고 다시 배포해 주세요.';

/* ------------------------------------------------------------------ */
/* 설정                                                                */
/* ------------------------------------------------------------------ */

function liveClientNames() {
  const env = (typeof process !== 'undefined' && process.env) || {};
  const raw = String(env.SCHEDULE_LIVE_CLIENT_NAMES || '').trim();
  if (!raw) return DEFAULT_LIVE_CLIENT_NAMES.slice();
  const list = raw
    .split(',')
    .map(function (s) { return s.trim(); })
    .filter(Boolean);
  return list.length ? list : DEFAULT_LIVE_CLIENT_NAMES.slice();
}

function isLiveClientName(name) {
  return liveClientNames().indexOf(String(name == null ? '' : name).trim()) !== -1;
}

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
  const name = String(input && input.name ? input.name : '').trim();
  const firstParsed = parseYmd(input && input.first_upload) || parseYmd('2027-01-19');
  let monthly = Number(input && input.monthly_count);
  if (!isFinite(monthly) || !monthly) monthly = 4;
  monthly = Math.min(6, Math.max(2, Math.round(monthly)));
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

function buildCycleRuleText(cycle) {
  return (
    MARKER +
    ' 규칙=원고=촬영-4영업일/촬영=업로드-5영업일/편집=업로드-2영업일/업로드=' +
    cycle.cadenceLabel +
    '(주말→다음 월요일)'
  );
}

function buildCycleTaskRuleText(cycle, task) {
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
  const whoM = /담당자\s*=\s*([^·\n]+)/.exec(s);
  const ruleM = /규칙\s*=\s*([^\n]+)/.exec(s);
  return {
    stepLabel: stepM ? stepM[1].trim() : '',
    assignee: whoM ? whoM[1].trim() : '',
    rule: ruleM ? ruleM[1].trim() : '',
  };
}

function parseClientSummary(text) {
  const s = String(text || '');
  const cadenceM = /(주 1회|주 2회|격주)/.exec(s);
  return { cadenceLabel: cadenceM ? cadenceM[1] : '' };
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

function selectName(prop) {
  return prop && prop.select && prop.select.name ? String(prop.select.name) : '';
}

function relationIds(prop) {
  if (!prop || !Array.isArray(prop.relation)) return [];
  return prop.relation.map(function (r) {
    return r && r.id ? String(r.id) : '';
  }).filter(Boolean);
}

function numberValue(prop) {
  return prop && typeof prop.number === 'number' && isFinite(prop.number) ? prop.number : null;
}

function urlValue(prop) {
  return prop && typeof prop.url === 'string' ? prop.url : '';
}

function formulaText(prop) {
  if (!prop || !prop.formula) return '';
  const f = prop.formula;
  if (typeof f.string === 'string') return f.string;
  if (typeof f.number === 'number') return String(f.number);
  if (typeof f.boolean === 'boolean') return f.boolean ? 'true' : '';
  return '';
}

function peopleNames(prop) {
  if (!prop || !Array.isArray(prop.people)) return [];
  return prop.people
    .map(function (u) { return u && u.name ? String(u.name) : ''; })
    .filter(Boolean);
}

/** 날짜 속성 → KST 기준 YYYY-MM-DD (시간이 붙은 값도 하루 날짜로 정규화) */
function kstYmdFromIso(value) {
  const str = String(value == null ? '' : value).trim();
  if (!str) return '';
  if (/^\d{4}-\d{2}-\d{2}$/.test(str)) return str;
  const m = /^(\d{4}-\d{2}-\d{2})T/.exec(str);
  if (m && /(?:Z|[+-]00:?00)$/.test(str)) {
    const dt = new Date(str);
    if (!isNaN(dt.getTime())) return new Date(dt.getTime() + 9 * 3600 * 1000).toISOString().slice(0, 10);
  }
  if (m) return m[1];
  const dt = new Date(str);
  if (!isNaN(dt.getTime())) return new Date(dt.getTime() + 9 * 3600 * 1000).toISOString().slice(0, 10);
  return '';
}

function dateYmd(prop) {
  return kstYmdFromIso(dateStart(prop));
}

function normId(v) {
  return String(v == null ? '' : v).replace(/-/g, '').toLowerCase();
}

function pad2(n) {
  return String(n).padStart(2, '0');
}

function stepFromCycleKey(key) {
  const parts = String(key == null ? '' : key).split(':');
  if (parts.length < 5 || parts[0] !== 'cycle') return '';
  let suffix = parts[parts.length - 1];
  if (STEP_ALIASES[suffix]) suffix = STEP_ALIASES[suffix];
  return STEP_BY_KEY[suffix] ? suffix : '';
}

function stepFromStageTitle(title) {
  const t = String(title == null ? '' : title).trim();
  if (/원고/.test(t)) return 'script';
  if (/촬영/.test(t)) return 'shoot';
  if (/편집/.test(t)) return 'edit';
  if (/업로드/.test(t)) return 'upload';
  return '';
}

/**
 * 릴스 묶음의 월(YYYY-MM) 결정
 * 1) 계약 회차가 "11월분·12월분·1월분" 같은 월 표기면 그 달(연도는 계약 시작일 기준으로 보정)
 * 2) 아니면 계약 시작일의 달
 * 3) 없으면 넘겨 준 날짜(부모 마감일 등)의 달
 */
function resolveReelYm(props, fallbackYmd) {
  const p = props || {};
  const round = selectName(p[P.taskRound]);
  const m = /^(\d{1,2})월분$/.exec(round);
  const cs = dateYmd(p[P.taskContractStart]);
  const fb = kstYmdFromIso(fallbackYmd);
  const base = /^\d{4}-\d{2}/.test(cs) ? cs : /^\d{4}-\d{2}/.test(fb) ? fb : '';
  if (m) {
    const mm = Number(m[1]);
    let year;
    if (base) {
      const by = Number(base.slice(0, 4));
      const bm = Number(base.slice(5, 7));
      year = by + (mm < bm - 6 ? 1 : mm > bm + 6 ? -1 : 0);
    } else {
      const tk = new Date(Date.now() + 9 * 3600 * 1000);
      const ty = tk.getUTCFullYear();
      const tm = tk.getUTCMonth() + 1;
      year = ty + (mm < tm - 6 ? 1 : mm > tm + 6 ? -1 : 0);
    }
    return year + '-' + pad2(mm);
  }
  return base ? base.slice(0, 7) : '';
}

function reelNoFromPage(page) {
  const props = (page && page.properties) || {};
  const seq = numberValue(props[P.taskSeq]);
  if (seq !== null) return pad2(Math.round(seq));
  const m = /릴스\s*(\d+)/.exec(pageTitle(page));
  if (m) return pad2(m[1]);
  return '';
}

function pageUrl(page) {
  if (page && page.url) return page.url;
  const id = page && page.id ? String(page.id).replace(/-/g, '') : '';
  return id ? 'https://www.notion.so/' + id : '';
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

function cycleTaskProperties(cycle, task, clientPageId) {
  const props = {};
  props[P.taskTitle] = titleProp('릴스' + task.no + ' · ' + task.stage);
  props[P.taskClientLink] = relationProp(clientPageId ? [clientPageId] : []);
  props[P.taskStatus] = selectProp('대기');
  props[P.taskDue] = dateProp(task.due);
  props[P.taskGenKey] = richText(task.key);
  props[P.taskRule] = richText(buildCycleTaskRuleText(cycle, task));
  props[P.taskGoal] = numberProp(cycle.monthlyCount);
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
  props[P.taskRule] = richText(MARKER + ' 단계=' + stage.stage + ' · 담당자=' + who + ' · 규칙=단건추가');
  return props;
}

/* ------------------------------------------------------------------ */
/* 페이지 조회 / 생성 / 수정 / 아카이브                                   */
/* ------------------------------------------------------------------ */

function sameId(a, b) {
  return String(a || '').replace(/-/g, '').toLowerCase() === String(b || '').replace(/-/g, '').toLowerCase();
}

/**
 * 마커가 들어간 행만 조회한다.
 * - 1차: 노션 query filter(rich_text contains '[웹앱등록]')
 * - 2차: 응답을 JS에서 한 번 더 확인(마커 없는 행·휴지통 행 제외)
 */
async function queryMarkedPages(kind, markerProp) {
  const info = targetInfo(kind);
  const filter = { property: markerProp, rich_text: { contains: MARKER } };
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
  return all.filter(function (p) {
    if (!p) return false;
    if (p.archived === true || p.in_trash === true) return false;
    const props = p.properties || {};
    return plainRichText(props[markerProp]).indexOf(MARKER) !== -1;
  });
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

function mapClientPage(p) {
  const props = p.properties || {};
  const summaryText = plainRichText(props[P.clientSummary]);
  const parsed = parseClientSummary(summaryText);
  const monthlyProp = props[P.clientMonthly];
  const contractEnd = dateYmd(props[P.clientContractEnd]) || dateYmd(props[P.clientContractEndAll]);
  return {
    id: p.id,
    name: pageTitle(p) || '이름 없음',
    monthly_count: monthlyProp && typeof monthlyProp.number === 'number' ? monthlyProp.number : null,
    first_upload: dateYmd(props[P.clientFirstUpload]),
    script_date: dateYmd(props[P.clientScriptDate]),
    shoot_date: dateYmd(props[P.clientShootDate]),
    contract_start: dateYmd(props[P.clientContractStart]),
    contract_end: contractEnd,
    period: plainRichText(props[P.clientPeriod]),
    check_status: selectName(props[P.clientCheckStatus]),
    summary: summaryText,
    cadence_label: parsed.cadenceLabel,
    drive_url: urlValue(props[P.clientDrive]),
    contract_note: plainRichText(props[P.clientContractNote]),
    round_plan: plainRichText(props[P.clientRoundPlan]),
    notion_url: pageUrl(p),
    created_time: p.created_time || '',
  };
}

function mapTaskPage(p, nameById) {
  const props = p.properties || {};
  const ruleText = plainRichText(props[P.taskRule]);
  const genKey = plainRichText(props[P.taskGenKey]);
  const rel = relationIds(props[P.taskClientLink]);
  const clientId = rel.length ? rel[0] : '';
  const meta = parseRuleText(ruleText);
  const parts = genKey.split(':');
  const suffixRaw = parts.length >= 5 ? parts[parts.length - 1] : '';
  const suffix = STEP_ALIASES[suffixRaw] || suffixRaw;
  let step = '';
  if (STEP_BY_KEY[suffix]) step = suffix;
  else if (STEP_BY_LABEL[meta.stepLabel]) step = STEP_BY_LABEL[meta.stepLabel];
  else step = 'etc';
  const stepDef = STEP_BY_KEY[step] || null;
  const nameFromKey = genKey.indexOf('cycle:') === 0 && parts.length >= 3 ? parts[1] : '';
  const clientName = (nameById && nameById[clientId]) || nameFromKey || '공통';
  const status = selectName(props[P.taskStatus]) || '대기';
  const people = peopleNames(props['담당자']);
  return {
    id: p.id,
    title: pageTitle(p) || '제목 없음',
    client_id: clientId,
    client_name: clientName,
    status: status,
    due: dateYmd(props[P.taskDue]),
    gen_key: genKey,
    step: step,
    stage: stepDef ? stepDef.short : '기타',
    stage_label: stepDef ? stepDef.stage : '기타',
    assignee: people.join(', ') || meta.assignee || '미배정',
    editor: plainRichText(props[P.taskEditor]),
    topic: plainRichText(props[P.taskTopic]),
    is_cycle: genKey.indexOf('cycle:') === 0,
    notion_url: pageUrl(p),
    created_time: p.created_time || '',
  };
}

/**
 * 마커 행(165건 등)에서 실서버 노출 범위(최영수 대표님)만 골라 낸다.
 *
 * 최영수 대표님의 실데이터는 웹앱이 만든 cycle 키가 아니라
 * '릴스NN_마감' 부모 행 + 하위 항목(원고작성·촬영·편집디렉팅·업로드) 계층으로 들어 있다.
 * 그래서 부모의 실제 속성(계약 회차/계약 시작일/콘텐츠)과 하위 행(작업명/작업 상태/마감일)을
 * 읽어 화면이 쓰는 cycle:{대표님}:{YYYY-MM}:{NN}:{step} 형태로 변환한다(노션은 쓰지 않음).
 */
async function buildState() {
  const cfg = notionConfig();
  if (!cfg.token) {
    return { ok: true, configured: false, clients: [], tasks: [], fetched_at: new Date().toISOString() };
  }
  const both = await Promise.all([
    queryMarkedPages('client', P.clientSummary),
    queryMarkedPages('task', P.taskRule),
  ]);
  const allClientPages = both[0];
  const taskPages = both[1];

  const scopedClientPages = allClientPages.filter(function (p) { return isLiveClientName(pageTitle(p)); });
  const clients = scopedClientPages.map(mapClientPage).sort(function (a, b) {
    return String(a.name).localeCompare(String(b.name), 'ko');
  });
  const nameById = {};
  clients.forEach(function (c) { nameById[c.id] = c.name; });

  const pageById = {};
  taskPages.forEach(function (p) { pageById[normId(p.id)] = p; });

  const finalByKey = {};
  const keyOrder = [];
  const usedChildIds = {};
  function putTask(task) {
    if (!finalByKey[task.gen_key]) keyOrder.push(task.gen_key);
    finalByKey[task.gen_key] = task;
  }

  // ① 계층(부모 릴스 → 하위 4단계)으로 실제 속성을 읽어 cycle 작업으로 변환
  scopedClientPages.forEach(function (cp) {
    const client = mapClientPage(cp);
    const parents = taskPages.filter(function (p) {
      if (sameId(p.id, cp.id)) return false;
      const rel = relationIds(p.properties && p.properties[P.taskClientLink]);
      if (!rel.some(function (rid) { return sameId(rid, cp.id); })) return false;
      return relationIds(p.properties && p.properties[P.taskChildren]).length > 0;
    });
    parents.forEach(function (pp) {
      const props = pp.properties || {};
      const childIds = relationIds(props[P.taskChildren]);
      const no = reelNoFromPage(pp);
      const topic = plainRichText(props[P.taskTopic]);
      const round = selectName(props[P.taskRound]);
      const roundStart = dateYmd(props[P.taskContractStart]);
      const roundEnd = dateYmd(props[P.taskContractEnd]);
      const ym = resolveReelYm(props, roundStart || dateYmd(props[P.taskDue]));
      const parentStatus = selectName(props[P.taskStatus]);
      const parentStage = formulaText(props[P.taskProgress]);
      childIds.forEach(function (cid, idx) {
        const child = pageById[normId(cid)];
        if (!child) return;
        const cprops = child.properties || {};
        const childTitle = pageTitle(child);
        const ownKey = plainRichText(cprops[P.taskGenKey]);
        const ownStep = stepFromCycleKey(ownKey);
        const step = ownStep || stepFromStageTitle(childTitle);
        if (!step) return;
        const stepDef = STEP_BY_KEY[step];
        const useOwn = ownStep && ownKey.indexOf('cycle:') === 0;
        const genKey = useOwn
          ? ownKey
          : 'cycle:' + client.name + ':' + (ym || 'etc') + ':' + (no || pad2(idx + 1)) + ':' + step;
        const ruleText = plainRichText(cprops[P.taskRule]);
        const rule = parseRuleText(ruleText);
        const people = peopleNames(cprops['담당자']);
        const dayM = /작업일\s*=\s*(\d{4}-\d{2}-\d{2})/.exec(ruleText);
        usedChildIds[normId(child.id)] = true;
        putTask({
          id: child.id,
          title: '릴스' + (no || pad2(idx + 1)) + ' · ' + stepDef.stage,
          client_id: cp.id,
          client_name: client.name,
          status: selectName(cprops[P.taskStatus]) || '대기',
          due: dateYmd(cprops[P.taskDue]),
          gen_key: genKey,
          step: step,
          stage: stepDef.short,
          stage_label: stepDef.stage,
          assignee: people.join(', ') || rule.assignee || '미배정',
          is_cycle: true,
          notion_url: pageUrl(child),
          created_time: child.created_time || '',
          topic: topic,
          editor: plainRichText(cprops[P.taskEditor]),
          task_day: dayM ? dayM[1] : '',
          result_url: urlValue(cprops[P.taskResult]),
          reel_no: no,
          reel_round: round,
          round_start: roundStart,
          round_end: roundEnd,
          reel_status: parentStatus,
          reel_stage: parentStage,
          parent_id: pp.id,
          parent_title: pageTitle(pp),
          parent_notion_url: pageUrl(pp),
          gen_key_derived: !useOwn,
        });
      });
    });
  });

  // ② '기존 노션 연결'로 gen_key가 박힌 행(마커 있음, 계층에 없는 행)은 그 키 그대로 합친다. 같은 키면 ②가 우선.
  taskPages.forEach(function (p) {
    if (usedChildIds[normId(p.id)]) return;
    const props = p.properties || {};
    const key = plainRichText(props[P.taskGenKey]);
    if (key.indexOf('cycle:') !== 0) return;
    const step = stepFromCycleKey(key);
    if (!step) return;
    const parts = key.split(':');
    const keyName = parts[1] || '';
    const rel = relationIds(props[P.taskClientLink]);
    const clientId = rel.length ? rel[0] : '';
    const clientName = (nameById && nameById[clientId]) || keyName;
    if (!isLiveClientName(clientName)) return;
    const mapped = mapTaskPage(p, nameById);
    if (mapped.client_name !== clientName) mapped.client_name = clientName;
    if (clientId) mapped.client_id = clientId;
    const parentId = relationIds(props[P.taskParent])[0] || '';
    const parentPage = parentId ? pageById[normId(parentId)] : null;
    if (parentPage) {
      const pp = parentPage.properties || {};
      mapped.reel_no = reelNoFromPage(parentPage) || parts[3] || '';
      mapped.reel_round = selectName(pp[P.taskRound]);
      mapped.round_start = dateYmd(pp[P.taskContractStart]);
      mapped.round_end = dateYmd(pp[P.taskContractEnd]);
      mapped.parent_id = parentId;
      mapped.parent_title = pageTitle(parentPage);
      mapped.parent_notion_url = pageUrl(parentPage);
      if (!mapped.topic) mapped.topic = plainRichText(pp[P.taskTopic]);
    } else {
      mapped.reel_no = parts[3] || '';
    }
    mapped.gen_key_derived = false;
    putTask(mapped);
  });

  const tasks = keyOrder.map(function (k) { return finalByKey[k]; });
  tasks.sort(function (a, b) {
    const da = a.due || '9999-12-31';
    const db = b.due || '9999-12-31';
    if (da !== db) return da < db ? -1 : 1;
    return String(a.title).localeCompare(String(b.title), 'ko');
  });
  return { ok: true, configured: true, clients: clients, tasks: tasks, fetched_at: new Date().toISOString() };
}

/* ------------------------------------------------------------------ */
/* 기존 노션 행 연결(월분·단계·기한)                                        */
/* ------------------------------------------------------------------ */

/** 관계(relation) 필터로 행 전체 조회 (페이지네이션) */
async function queryRelationPages(kind, property, id) {
  const info = targetInfo(kind);
  const filter = { property: property, relation: { contains: id } };
  const all = [];
  let cursor = null;
  for (let page = 0; page < 20; page += 1) {
    const body = { page_size: 100, filter: filter };
    if (cursor) body.start_cursor = cursor;
    const res = await notionRequest(info.endpoint, { method: 'POST', body: body });
    const results = res && Array.isArray(res.results) ? res.results : [];
    for (let i = 0; i < results.length; i += 1) all.push(results[i]);
    if (res && res.has_more && res.next_cursor) cursor = res.next_cursor;
    else break;
  }
  return all.filter(function (p) { return p && p.archived !== true && p.in_trash !== true; });
}

/** '+ 기존 노션 연결' 목록: 이 대표님에게 연결된 실제 업무DB 행 전부 + 현재 화면 연결 여부 */
async function listConnectCandidates(clientId) {
  const clientPage = await getPage(clientId);
  if (!clientPage || clientPage.archived === true || clientPage.in_trash === true) {
    const e = new Error('대표님 페이지를 찾지 못했어요.');
    e.status = 404;
    throw e;
  }
  const clientName = pageTitle(clientPage);
  if (!isLiveClientName(clientName)) {
    const e = new Error('지금 실서버 노출 범위(' + liveClientNames().join(', ') + ') 밖의 대표님이에요.');
    e.status = 403;
    e.code = 'out_of_scope';
    throw e;
  }
  const both = await Promise.all([
    queryRelationPages('task', P.taskClientLink, clientId),
    queryMarkedPages('task', P.taskRule),
  ]);
  const linked = both[0];
  const marked = both[1];
  const mappedParentIds = {};
  const mappedChildIds = {};
  marked.forEach(function (p) {
    const props = p.properties || {};
    const kids = relationIds(props[P.taskChildren]);
    const rel = relationIds(props[P.taskClientLink]);
    if (kids.length && rel.some(function (rid) { return sameId(rid, clientId); })) {
      mappedParentIds[normId(p.id)] = true;
    }
  });
  marked.forEach(function (p) {
    const props = p.properties || {};
    const parents = relationIds(props[P.taskParent]);
    if (parents.some(function (par) { return mappedParentIds[normId(par)]; })) mappedChildIds[normId(p.id)] = true;
  });
  const byId = {};
  linked.forEach(function (p) { byId[normId(p.id)] = p; });
  const candidates = linked.map(function (p) {
    const props = p.properties || {};
    const parentIds = relationIds(props[P.taskParent]);
    const parentId = parentIds.length ? parentIds[0] : '';
    const parentPage = parentId ? byId[normId(parentId)] : null;
    const nid = normId(p.id);
    const hasChildren = relationIds(props[P.taskChildren]).length > 0;
    return {
      id: p.id,
      title: pageTitle(p) || '제목 없음',
      status: selectName(props[P.taskStatus]) || '대기',
      due: dateYmd(props[P.taskDue]),
      gen_key: plainRichText(props[P.taskGenKey]),
      round: selectName(props[P.taskRound]),
      topic: plainRichText(props[P.taskTopic]),
      parent_id: parentId,
      parent_title: parentPage ? pageTitle(parentPage) : '',
      has_children: hasChildren,
      has_marker: plainRichText(props[P.taskRule]).indexOf(MARKER) !== -1,
      mapped: !!mappedParentIds[nid] || !!mappedChildIds[nid],
      notion_url: pageUrl(p),
    };
  });
  candidates.sort(function (a, b) {
    if (a.mapped !== b.mapped) return a.mapped ? 1 : -1;
    return String(a.title).localeCompare(String(b.title), 'ko') || String(a.id).localeCompare(String(b.id));
  });
  return {
    ok: true,
    client_id: clientId,
    client_name: clientName,
    count: candidates.length,
    mapped_count: candidates.filter(function (c) { return c.mapped; }).length,
    candidates: candidates,
  };
}

/** 기준일 + 1개월 − 1일 (예: 11/20 → 12/19, 12/20 → 01/19) */
function addOneMonthMinusDayYmd(ymd) {
  const d = parseYmd(ymd);
  if (!d) return '';
  const next = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate()));
  next.setUTCDate(next.getUTCDate() - 1);
  return toYmd(next);
}

/**
 * 기존 노션 업무DB 행에 월분·단계·기한을 연결/변경한다.
 * - 기존 스키마에 있는 속성만 쓴다: 계약 회차(select) · 계약 시작일/마감일(date) · 일정 생성 키(rich_text) · 마감일(date) · 콘텐츠(rich_text) · 일정 규칙(rich_text, 마커만 덧붙임)
 * - 본문(blocks)은 건드리지 않는다.
 * - 작업 상태 변경은 이 함수로 하지 않는다(기존 PATCH 상태 변경은 [웹앱등록] 마커 가드 유지).
 */
async function applyTaskConnection(id, connect) {
  const cfg = notionConfig();
  if (!cfg.token) {
    const e = new Error(NOT_CONFIGURED_MSG);
    e.code = 'not_configured';
    e.status = 503;
    throw e;
  }
  const c = connect || {};
  const page = await getPage(id);
  if (!page || page.archived === true || page.in_trash === true) {
    const e = new Error('해당 할 일을 찾지 못했어요. 이미 아카이브됐을 수 있어요.');
    e.status = 404;
    throw e;
  }
  const props = page.properties || {};

  // 범위 확인 — 클라이언트 연결(없으면 부모 행의 클라이언트, 없으면 기존 키의 대표님명)이 실서버 노출 범위여야 한다
  let clientId = relationIds(props[P.taskClientLink])[0] || '';
  let clientName = '';
  if (!clientId) {
    const parentId0 = relationIds(props[P.taskParent])[0] || '';
    if (parentId0) {
      try {
        const pp0 = await getPage(parentId0);
        clientId = relationIds(pp0 && pp0.properties && pp0.properties[P.taskClientLink])[0] || '';
      } catch (e) { /* ignore */ }
    }
  }
  if (clientId) {
    try {
      const cp = await getPage(clientId);
      clientName = pageTitle(cp);
    } catch (e) { clientName = ''; }
  }
  if (!clientName) {
    const exKey = plainRichText(props[P.taskGenKey]);
    if (exKey.indexOf('cycle:') === 0) clientName = exKey.split(':')[1] || '';
  }
  if (!isLiveClientName(clientName)) {
    const e = new Error('지금 실서버 노출 범위(' + liveClientNames().join(', ') + ') 밖의 행은 연결할 수 없어요.');
    e.status = 403;
    e.code = 'out_of_scope';
    throw e;
  }

  const monthRaw = String(c.month == null ? '' : c.month).trim();
  if (monthRaw && !/^\d{4}-(0[1-9]|1[0-2])$/.test(monthRaw)) {
    const e = new Error('월분은 YYYY-MM 형식으로 골라 주세요.');
    e.status = 400;
    throw e;
  }
  const month = monthRaw;
  const stepRaw = String(c.step == null ? '' : c.step).trim();
  if (stepRaw && !STEP_BY_KEY[stepRaw]) {
    const e = new Error('단계는 script·shoot·edit·upload 중 하나여야 해요.');
    e.status = 400;
    throw e;
  }
  const step = stepRaw;
  const hasDue = Object.prototype.hasOwnProperty.call(c, 'due');
  const dueRaw = hasDue ? String(c.due == null ? '' : c.due).trim() : '';
  if (hasDue && dueRaw && !parseYmd(dueRaw)) {
    const e = new Error('기한은 YYYY-MM-DD 형식으로 입력해 주세요.');
    e.status = 400;
    throw e;
  }
  const isParent = relationIds(props[P.taskChildren]).length > 0;
  const patch = {};
  const out = { ok: true, id: page.id, action: '', gen_key: '', due: '', round: '', round_start: '', round_end: '', marker_added: false };
  const existingRule = plainRichText(props[P.taskRule]);
  const hasMarker = existingRule.indexOf(MARKER) !== -1;

  if (isParent && !step) {
    // 릴스 묶음(부모) 행 — 월분만 바꾼다: 계약 회차 = N월분, 계약 시작일 = 그 달 20일, 계약 마감일 = +1개월 −1일
    if (!month) {
      const e = new Error('바꿀 월분을 선택해 주세요.');
      e.status = 400;
      throw e;
    }
    const mm = Number(month.slice(5, 7));
    const roundName = mm + '월분';
    const roundStart = month + '-20';
    const roundEnd = addOneMonthMinusDayYmd(roundStart);
    patch[P.taskRound] = selectProp(roundName);
    patch[P.taskContractStart] = dateProp(roundStart);
    patch[P.taskContractEnd] = dateProp(roundEnd);
    out.action = 'reel_month';
    out.round = roundName;
    out.round_start = roundStart;
    out.round_end = roundEnd;
  } else {
    // 단계 행 — 일정 생성 키에 월분·릴스번호·단계를 기록
    if (!month) {
      patch[P.taskGenKey] = richText('');
      out.action = 'clear';
    } else if (step) {
      let reelNo = String(c.reel_no == null ? '' : c.reel_no).replace(/[^0-9]/g, '');
      if (!reelNo) {
        const exKey = plainRichText(props[P.taskGenKey]);
        const kp = exKey.split(':');
        if (kp.length >= 5 && /^\d+$/.test(kp[3] || '')) reelNo = String(Number(kp[3]));
      }
      if (!reelNo) {
        const parentId = relationIds(props[P.taskParent])[0] || '';
        if (parentId) {
          try {
            const pp = await getPage(parentId);
            reelNo = reelNoFromPage(pp).replace(/[^0-9]/g, '');
          } catch (e) { /* ignore */ }
        }
      }
      if (!reelNo) {
        const tm = /릴스\s*(\d+)/.exec(pageTitle(page));
        if (tm) reelNo = tm[1];
      }
      if (!reelNo) {
        const e = new Error('릴스 번호를 입력해 주세요.');
        e.status = 400;
        throw e;
      }
      const key = 'cycle:' + clientName + ':' + month + ':' + pad2(Number(reelNo)) + ':' + step;
      patch[P.taskGenKey] = richText(key);
      out.action = 'connect';
      out.gen_key = key;
    } else {
      // 월분만 있고 단계가 없으면 기존 키의 단계를 그대로 쓰거나, 기존 키가 있으면 새 월로 옮긴다
      const exKey = plainRichText(props[P.taskGenKey]);
      const exStep = stepFromCycleKey(exKey);
      const kp = exKey.split(':');
      let reelNo = String(c.reel_no == null ? '' : c.reel_no).replace(/[^0-9]/g, '') || (kp.length >= 5 ? kp[3] || '' : '');
      if (exStep && reelNo) {
        const key = 'cycle:' + clientName + ':' + month + ':' + pad2(Number(reelNo)) + ':' + exStep;
        patch[P.taskGenKey] = richText(key);
        out.action = 'connect';
        out.gen_key = key;
      } else {
        const e = new Error('연결할 단계를 선택해 주세요.');
        e.status = 400;
        throw e;
      }
    }
    if (hasDue) {
      patch[P.taskDue] = dateProp(dueRaw || '');
      out.due = dueRaw;
    }
    if (Object.prototype.hasOwnProperty.call(c, 'topic')) {
      const topicVal = String(c.topic == null ? '' : c.topic).trim().slice(0, 300);
      if (topicVal) patch[P.taskTopic] = richText(topicVal);
    }
    // 연결된 행은 웹앱 조회 대상이 되도록 마커만 덧붙인다(기존 규칙 문구는 그대로 보존).
    if (!hasMarker && (patch[P.taskGenKey] !== undefined || hasDue || patch[P.taskTopic] !== undefined)) {
      const appended = existingRule ? existingRule + ' | ' + MARKER : MARKER;
      patch[P.taskRule] = richText(appended);
      out.marker_added = true;
    }
  }

  if (!Object.keys(patch).length) {
    const e = new Error('바꿀 값이 없어요.');
    e.status = 400;
    throw e;
  }
  await updatePage(id, patch);
  return out;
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
  else if (e.status === 400 || e.status === 401 || e.status === 403 || e.status === 404 || e.status === 409 || e.status === 429) status = e.status;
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
  MARKER: MARKER,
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
  buildCycle: buildCycle,
  buildCycleRuleText: buildCycleRuleText,
  buildCycleTaskRuleText: buildCycleTaskRuleText,
  clientSummaryText: clientSummaryText,
  parseRuleText: parseRuleText,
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
  queryMarkedPages: queryMarkedPages,
  createPage: createPage,
  getPage: getPage,
  updatePage: updatePage,
  archivePage: archivePage,
  mapClientPage: mapClientPage,
  mapTaskPage: mapTaskPage,
  buildState: buildState,
  liveClientNames: liveClientNames,
  isLiveClientName: isLiveClientName,
  queryRelationPages: queryRelationPages,
  listConnectCandidates: listConnectCandidates,
  applyTaskConnection: applyTaskConnection,
  addOneMonthMinusDayYmd: addOneMonthMinusDayYmd,
  stepFromCycleKey: stepFromCycleKey,
  stepFromStageTitle: stepFromStageTitle,
  resolveReelYm: resolveReelYm,
  stampKst: stampKst,
  rand4: rand4,
  send: send,
  readJson: readJson,
  errorPayload: errorPayload,
  runWithConcurrency: runWithConcurrency,
};
