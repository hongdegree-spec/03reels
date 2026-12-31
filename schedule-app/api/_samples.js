'use strict';

/**
 * 분야별 공통 샘플 원고 — 업무DB 안에서만 관리한다(새 DB 없음)
 * - 상위 릴스의 `샘플 분야`(select)에 분야를 적는다. 선택지 목록이 곧 분야 목록이다.
 * - `샘플 분야`가 있고 `클라이언트 연결`이 비어 있으면 남은 샘플, 연결돼 있으면 그 대표님이 쓰는 샘플이다.
 * - 회차에 넣으면 대표님에게 연결하고 [웹앱등록] 표시를 붙인다. 남은 샘플에는 표시가 없어 화면에 나오지 않는다.
 * - 숨긴 분야는 업무DB의 기록 행(일정 생성 키 field-hide:이름)으로 남긴다.
 */

const N = require('./_notion');
const P = N.P;
const HIDE = 'field-hide:';

function bare(id) { return String(id || '').replace(/-/g, '').toLowerCase(); }
function keyOf(page) { return N.plainRichText(page.properties[P.taskGenKey]); }
function reelNo(page) { return Number((/^릴스\s*_?\s*(\d+)/.exec(N.pageTitle(page)) || [])[1] || 0); }
function fieldOf(page) { return N.selectName(page.properties[P.taskSample]); }

function schemaPath() {
  const cfg = N.notionConfig();
  return cfg.usesDataSources ? '/data_sources/' + cfg.taskDsId : '/databases/' + cfg.taskDbId;
}
/* 노션 `샘플 분야` 칸의 선택지. 칸이 아직 없으면 빈 목록 */
async function options() {
  const db = await N.notionRequest(schemaPath());
  const prop = db.properties && db.properties[P.taskSample];
  return (prop && prop.select && prop.select.options) || [];
}
async function saveOptions(list) {
  const properties = {};
  properties[P.taskSample] = { select: { options: list } };
  await N.notionRequest(schemaPath(), { method: 'PATCH', body: { properties: properties } });
}
async function hiddenRows() {
  return (await N.queryPages('task', { property: P.taskGenKey, rich_text: { starts_with: HIDE } })).filter(function (p) { return keyOf(p).indexOf(HIDE) === 0; });
}
/* `샘플 분야`가 적힌 상위 릴스 전부. name을 주면 그 분야만 */
async function tops(name) {
  const rows = await N.queryPages('task', { and: [
    { property: P.taskSample, select: name ? { equals: name } : { is_not_empty: true } },
    { property: P.taskParent, relation: { is_empty: true } },
  ] });
  return rows;
}
/* 회차에 새로 넣을 수 없는 까닭. 넣을 수 있으면 '' */
function whyNot(p) {
  if (!fieldOf(p) || !N.isReel(p) || N.relationIds(p.properties[P.taskParent]).length) return '샘플 릴스가 아니에요';
  if (N.relationIds(p.properties[P.taskClientLink]).length) return '다른 대표님이 쓰고 있어요';
  if (N.selectName(p.properties[P.taskStatus]) === '완료') return '이미 완료했어요';
  if (keyOf(p) || N.selectName(p.properties[P.taskRound]) || N.dateStart(p.properties[P.taskRoundStart])) return '다른 회차에 묶여 있어요';
  return '';
}

/* 정식 회차에 넣기 전 `클라이언트` 칸에 적혀 있던 분야 이름. 없으면 '' */
function tagBefore(page) {
  const m = /분야태그=([^·|\n]*)/.exec(N.plainRichText(page.properties[P.taskRule]));
  return m ? m[1].trim() : '';
}
function tagOf(page) { return N.selectName(page.properties[P.taskClientName]); }

/* 분야를 떠난 뒤 남은 앱 표시만 지운다 */
function bareRule(text) {
  return String(text || '').split(N.MARKER).join('').replace(/ · 캘린더=등록/g, '').replace(/규칙=연장등록/g, '').replace(/분야태그=[^·|\n]*/g, '').replace(N.WAS_NO, '').trim();
}
/**
 * 샘플을 원래 분야로 돌려놓는다. 주제와 원고는 그대로 두고,
 * 그 대표님에게만 해당하는 회차·날짜·담당자·폴더와 촬영 이후 단계의 진행 상태는 비운다.
 * 상위 릴스를 마지막에 바꾼다. 중간에 멈춰도 다시 불러 이어서 할 수 있다
 */
async function giveBack(top, kids) {
  await N.runWithConcurrency(kids, 3, async function (k) {
    const t = N.mapTaskPage(k);
    const patch = {};
    patch[P.taskClientLink] = N.relationProp([]);
    patch[P.taskGenKey] = N.richText('');
    // 정식 회차에서 바꾼 이름은 원래 분야 이름으로 돌리고, 회차를 시작하며 새로 적은 대표님 이름은 비운다
    if (tagBefore(k)) patch[P.taskClientName] = N.selectProp(tagBefore(k));
    else if (tagOf(k) && (tagBefore(top) ? tagOf(k) === tagOf(top) : tagOf(k) !== tagOf(top))) patch[P.taskClientName] = N.selectProp('');
    if (t.step === 'script') {
      patch[P.taskRule] = N.richText(bareRule(N.plainRichText(k.properties[P.taskRule])));
      if (t.status !== '완료') patch[P.taskDue] = N.dateProp('');
    } else {
      patch[P.taskRule] = N.richText('');
      patch[P.taskStatus] = N.selectProp('대기');
      patch[P.taskDue] = N.dateProp('');
      patch[P.taskPeople] = N.peopleProp([]);
      patch[P.taskEditor] = N.richText('');
      patch[P.taskResult] = { url: null };
    }
    await N.updatePage(k.id, patch);
  });
  const patch = {};
  if (tagBefore(top)) patch[P.taskClientName] = N.selectProp(tagBefore(top));
  // 회차에 넣으면서 바꾼 번호는 원래대로 돌린다. 테스트 때 모두 00이 되어 그대로 두면 샘플끼리 구분되지 않는다
  const was = N.WAS_NO.exec(N.plainRichText(top.properties[P.taskRule]));
  if (was) patch[P.taskTitle] = N.titleProp(N.pageTitle(top).replace(/^(릴스\s*_?\s*)\d+/, '$1' + was[1].padStart(2, '0')));
  patch[P.taskGenKey] = N.richText('');
  patch[P.taskRule] = N.richText(bareRule(N.plainRichText(top.properties[P.taskRule])));
  patch[P.taskStatus] = N.selectProp('대기');
  patch[P.taskDue] = N.dateProp('');
  patch[P.taskRound] = { select: null };
  patch[P.taskRoundOrder] = N.numberProp(null);
  patch[P.taskRoundStart] = N.dateProp('');
  patch[P.taskRoundEnd] = N.dateProp('');
  patch[P.taskGoal] = N.numberProp(null);
  if (N.folderUrl(top.properties[P.taskResult])) patch[P.taskResult] = { url: null };
  patch[P.taskClientLink] = N.relationProp([]);
  await N.updatePage(top.id, patch);
}

module.exports = { tagBefore: tagBefore, tagOf: tagOf, HIDE: HIDE, bare: bare, reelNo: reelNo, fieldOf: fieldOf, options: options, saveOptions: saveOptions, hiddenRows: hiddenRows, keyOf: keyOf, tops: tops, whyNot: whyNot, giveBack: giveBack };
