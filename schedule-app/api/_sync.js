'use strict';

/**
 * 바깥에서 바뀐 것을 노션에 반영하는 규칙. AI 없이 정해진 조건으로만 움직인다.
 * - 상태는 '검토 요청'까지만 바꾼다. '완료'는 항상 사람이 누른다.
 * - 이미 완료된 단계의 날짜는 바꾸지 않는다.
 */

const N = require('./_notion');
const C = require('./_calendar');

const P = N.P;

/* 노션 할 일 → 날짜 d, 시간 t(한국 시간) */
function stepOf(t) {
  const v = String(t.due || '');
  const base = { id: t.id, status: t.status };
  if (v.length <= 10) return Object.assign(base, { d: v, t: '' });
  const k = new Date(Date.parse(v) + 9 * 3600000).toISOString();
  return Object.assign(base, { d: k.slice(0, 10), t: k.slice(11, 16) });
}
async function saveDue(x, date, time) {
  const patch = {};
  patch[P.taskDue] = N.dateProp(time ? date + 'T' + time + ':00+09:00' : date);
  await N.updatePage(x.id, patch);
  x.d = date;
  x.t = time;
}

/* 사람이 캘린더에서 옮긴 앱 일정의 날짜를 노션에 넣는다. reels의 날짜도 함께 고친다. 바꾼 릴스 단계 수를 돌려준다 */
async function pullRound(token, prefix, who, reels) {
  let n = 0;
  for (const m of await C.pullMoves(token, prefix, C.planOf(prefix, who, reels))) {
    for (const r of m.item.reels) {
      const x = r.steps[m.item.step];
      if (x.status === '완료') continue;
      await saveDue(x, m.date, m.time);
      if (m.item.step === 'upload' && r.parent && r.parent.status !== '완료') await saveDue(r.parent, m.date, '');
      n += 1;
    }
  }
  return n;
}

/**
 * 새 편집본이 올라온 편집 단계를 '검토 요청'으로 바꾼다. 바꿨으면 true
 * - 진행 중: 처음 보는 편집본이면 바꾼다. 사람이 되돌렸으면 같은 파일로 다시 바꾸지 않는다.
 * - 수정 중: 피드백할 때 있던 파일과 다른 새 파일이 올라왔을 때만 바꾼다. 그 기록이 없으면 지금 파일을 기준으로 적어만 둔다.
 */
async function editArrived(id, sigs) {
  const page = await N.getPage(id);
  if (!page || page.archived || page.in_trash || !N.hasMarker(page, P.taskRule)) return false;
  const rule = N.plainRichText(page.properties[P.taskRule]);
  const seen = N.seenEdit(rule);
  const status = N.mapTaskPage(page).status;
  const fresh = sigs.some(function (s) { return !seen || seen.indexOf(s) < 0; });
  if (!fresh || ['진행 중', '검토 요청', '수정 중'].indexOf(status) < 0) return false;
  const go = status === '진행 중' || (status === '수정 중' && !!seen);
  const patch = {};
  patch[P.taskRule] = N.richText(N.withSeenEdit(rule, sigs));
  if (go) patch[P.taskStatus] = N.selectProp('검토 요청');
  await N.updatePage(id, patch);
  return go;
}

module.exports = { stepOf: stepOf, pullRound: pullRound, editArrived: editArrived };
