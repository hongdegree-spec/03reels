/**
 * 스케줄 앱 자동 확인 — 구글 앱스 스크립트(script.google.com)에 붙여 넣고 install을 한 번 실행한다.
 * 10분마다 앱의 /api/check를 부르기만 한다. 드라이브·캘린더·노션은 앱이 확인하고, 이 스크립트에는 비밀값이 없다.
 */
var APP = 'https://hongproducing-schedule-app.vercel.app';

function install() {
  remove();
  ScriptApp.newTrigger('check').timeBased().everyMinutes(10).create();
  check();
}
function remove() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'check') ScriptApp.deleteTrigger(t);
  });
}
function check() {
  // 밤 11시~아침 7시에는 쉰다
  var hour = Number(Utilities.formatDate(new Date(), 'Asia/Seoul', 'H'));
  if (hour < 7 || hour >= 23) return;
  var res = UrlFetchApp.fetch(APP + '/api/check', { method: 'post', contentType: 'application/json', payload: '{}', muteHttpExceptions: true });
  console.log(res.getResponseCode() + ' ' + res.getContentText().slice(0, 500));
}
