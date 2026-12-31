/* 테스트 미리보기 — 주소에 ?demo=1 이 있거나 preview.html 로 열었을 때만 동작한다.
   서버 대신 이 파일의 가상 데이터로 답하므로 실제 노션·드라이브·캘린더는 바뀌지 않는다. 새로고침하면 처음 상태로 돌아간다. */
(function () {
  'use strict';
  if (!/[?&]demo=1(&|$)/.test(location.search) && !/\/preview(\.html)?$/.test(location.pathname)) return;

  // 구글 연결은 보류 중이라 기본은 꺼 둔다. 주소에 google=1을 붙이면 연결한 뒤의 화면을 볼 수 있다
  var google = /[?&]google=1(&|$)/.test(location.search);
  var STEPS = [['script', '원고작성', '게스트1 (예시)'], ['shoot', '촬영', '게스트2 (예시)'], ['edit', '편집디렉팅', '게스트2 (예시)'], ['upload', '업로드', '게스트1 (예시)']];
  var today = new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10);
  function off(n, from) { return new Date(Date.parse((from || today) + 'T00:00:00Z') + n * 86400000).toISOString().slice(0, 10); }
  function pad(n) { return String(n).padStart(2, '0'); }
  function link(id) { return 'https://drive.google.com/drive/folders/demo-' + id; }
  var clients = [];
  // 노션 클라이언트 DB에는 있지만 이 앱에 아직 없는 대표님 (노션에서 불러오기 후보)
  var waiting = [
    { id: 'w1', name: '대표님D', check_status: '테스트 진행', test: false, monthly_count: 4, first_upload: '', shoot_date: '', task_count: 3, ended: false, notion_url: 'https://www.notion.so/demo', created_time: '' },
    { id: 'w2', name: '대표님E (상담)', check_status: '', test: true, monthly_count: null, first_upload: '', shoot_date: '', task_count: 0, ended: false, notion_url: 'https://www.notion.so/demo', created_time: '' },
    { id: 'w3', name: '대표님F', check_status: '계약만료', test: false, monthly_count: 3, first_upload: '', shoot_date: '', task_count: 8, ended: true, notion_url: 'https://www.notion.so/demo', created_time: '' }
  ];
  var tasks = [];
  var files = {};  // 상위 릴스 id → 드라이브에서 찾은 파일

  function client(id, name) {
    clients.push({ id: id, name: name, monthly_count: 4, first_upload: '', script_date: '', shoot_date: '', contract_start: '', period: '', check_status: '진행 중', summary: '', cadence_label: '', folder_url: link(id), notion_url: 'https://www.notion.so/demo', created_time: '' });
  }
  function reel(c, no, o) {
    var id = c + '-r' + no;
    while (tasks.some(function (t) { return t.id === id; })) id += 'n'; // 번호를 다시 매기면 같은 번호가 남을 수 있다
    var base = { client_id: c, client_name: clients.filter(function (x) { return x.id === c; })[0].name, gen_key: '', editor: '', topic: '', folder_url: '', is_cycle: false, calendar_linked: false, notion_url: 'https://www.notion.so/demo', created_time: '' };
    function row(x) { tasks.push(Object.assign({}, base, x)); }
    row({ id: id, title: '릴스' + pad(no) + '_마감', step: 'etc', status: '대기', due: o.upload || '', parent_id: '', round: o.round, round_order: no, round_start: o.start, round_end: o.end, topic: o.topic || '', folder_url: o.folder || '', gen_key: o.key ? o.key + ':parent' : '', calendar_linked: !!o.cal });
    STEPS.forEach(function (s) {
      row({ id: id + '-' + s[0], title: s[1], step: s[0], status: (o.st || {})[s[0]] || '대기', due: o[s[0]] || '', parent_id: id, assignee: ((o.st || {})[s[0]] || '대기') === '대기' ? '미배정' : s[2], assignee_ids: ((o.st || {})[s[0]] || '대기') === '대기' ? [] : [s[2] === '게스트1 (예시)' ? 'demo-guest-1' : 'demo-guest-2'], editor: s[0] === 'edit' ? o.editor || '' : '', gen_key: o.key ? o.key + ':' + s[0] : '' });
    });
    if (o.files) files[id] = o.files;
    return id;
  }
  function found(name, list, sure, day) {
    return { sure: sure !== false, why: sure === false ? '번호가 달라 주제로 찾은 폴더예요.' : '', files: list.map(function (f) { return { id: name + f, sig: name + f, name: f, url: 'https://drive.google.com/file/d/demo', at: (day || off(-1)) + ' 14:20' }; }) };
  }
  var OK = '완료';
  // 상태를 바꾼 날의 기록 (s 시작 · r 검토 요청 · f 피드백 · d 완료)
  var LOG_OF = { '진행 중': 's', '검토 요청': 'r', '수정 중': 'f', '완료': 'd' };
  function log(t, status, undo, done) {
    t.history = (t.history || []).slice();
    if (status !== t.status || done) t.history = t.history.filter(function (h) { return h.k !== 'c'; });
    if (undo) { if ((t.history[t.history.length - 1] || {}).k === LOG_OF[t.status]) t.history.pop(); }
    else if (LOG_OF[status] && status !== t.status) t.history.push({ k: LOG_OF[status], d: today });
    if (done) t.history.push({ k: 'c', d: done });
  }
  var i;

  // 대표님A: 회차가 곧 끝나 연장 확인
  client('a', '대표님A');
  ['환절기 건강 습관', '아침 공복 루틴', '물 마시는 시간', '수면 전 습관'].forEach(function (t, n) {
    reel('a', 36 + n, { round: '2회차', start: off(-29), end: off(1), topic: t, script: n ? off(-26) : '', shoot: n > 1 ? off(-21) : '', upload: off(-14 + n * 5), folder: link('a' + n), st: { script: OK, shoot: OK, edit: OK, upload: n < 3 ? OK : '대기' } });
  });
  // 회차가 없는 기존 릴스: 다음 회차 시작하기에서 고를 수 있다. 42번은 이미 진행 중이라 고를 수 없다
  ['겨울 보습 루틴', '카페인 줄이기', '장 건강 음식'].forEach(function (t, n) { reel('a', 40 + n, { topic: t, script: '', st: n === 1 ? { script: OK } : {} }); });
  tasks.forEach(function (t) { if (t.id === 'a-r42') t.status = '진행 중'; });
  // 대표님B: 원고·촬영 단계
  client('b', '대표님B');
  ['손님 응대 순서', '메뉴판 바꾸기', '포장 용기 고르기', '단골 만드는 말'].forEach(function (t, n) {
    reel('b', 1 + n, { round: '1회차', start: off(-5), end: off(25), topic: t, script: n < 2 ? off(1) : off(-1), shoot: off(3), upload: off(8 + n * 4), st: { script: ['대기', '검토 요청', OK, OK][n] } });
  });
  // 대표님C: 편집 단계 — 촬영본 있음 · 없음 · 후보 · 편집본 올라옴
  client('c', '대표님C');
  [
    { topic: '여드름 관리 순서', upload: off(4), files: { name: '05여드름관리', shoot: found('s1', ['IMG_2101.MOV', 'IMG_2102.MOV']) } },
    { topic: '자외선 차단제 고르기', upload: off(6), files: { name: '06자외선차단제' } },
    { topic: '각질 관리 방법', upload: off(9), files: { name: '17각질관리', maybe: true, shoot: found('s3', ['IMG_2130.MOV'], false) } },
    { topic: '건조한 피부 관리', upload: off(3), editor: '편집자1', edit: google ? '진행 중' : '검토 요청', files: { name: '08건조한피부', shoot: found('s4', ['IMG_2140.MOV']), edit: found('e4', ['건조한피부_1차.mp4']) } }
  ].forEach(function (o, n) {
    reel('c', 5 + n, { round: '1회차', start: off(-12), end: off(18), topic: o.topic, script: n === 1 ? '' : off(-9), shoot: off(-4), upload: o.upload, editor: o.editor, files: o.files, st: { script: OK, shoot: OK, edit: o.edit } });
  });
  // 대표님D: 촬영 지남 · 촬영 하루 전 · 업로드 당일
  client('d', '대표님D');
  reel('d', 1, { round: '1회차', start: off(-9), end: off(21), topic: '스트레칭 순서', script: off(-5), shoot: off(-1), upload: off(7), st: { script: OK } });
  reel('d', 2, { round: '1회차', start: off(-9), end: off(21), topic: '바른 자세 만들기', script: off(-8), shoot: off(-7), upload: today, editor: '편집자1', st: { script: OK, shoot: OK, edit: OK } });
  reel('d', 3, { round: '1회차', start: off(-9), end: off(21), topic: '목 풀기', script: off(-2), shoot: off(1), upload: off(10), st: { script: OK } });
  // 피드백하고 2일이 지났는데 수정본이 없는 릴스
  reel('d', 4, { round: '1회차', start: off(-9), end: off(21), topic: '어깨 풀기', script: off(-8), shoot: off(-7), upload: off(12), editor: '편집자1', st: { script: OK, shoot: OK, edit: '수정 중' }, files: { name: '04어깨풀기', shoot: found('s5', ['IMG_2150.MOV'], true, off(-6)), edit: found('e5', ['어깨풀기_1차.mp4'], true, off(-3)) } });
  tasks.forEach(function (t) { if (t.id === 'd-r4-edit') { t.history = [{ k: 's', d: off(-6) }, { k: 'r', d: off(-3) }, { k: 'f', d: off(-2) }]; t.feedback_at = off(-2); t.edit_seen = ['e5어깨풀기_1차.mp4']; } });
  // 대표님E: 날짜를 아직 정하지 않은 새 회차
  client('e', '대표님E');
  for (i = 1; i <= 4; i += 1) reel('e', i, { round: '1회차', start: off(-2), end: off(28), topic: '' });
  // 대표님F: 회차가 오늘 끝나 다음 회차 시작 · 대표님G: 끝난 지 7일이 지나 인사이트
  client('f', '대표님F');
  client('g', '대표님G');
  [['f', off(-30), today], ['g', off(-38), off(-8)]].forEach(function (x) {
    for (i = 1; i <= 2; i += 1) reel(x[0], i, { round: '1회차', start: x[1], end: x[2], topic: ['첫 상담 안내', '자주 받는 질문'][i - 1], script: x[1], shoot: off(5, x[1]), upload: off(12 + i, x[1]), st: { script: OK, shoot: OK, edit: OK, upload: OK } });
  });
  // 대표님H: 테스트 1편 뒤 정식 4편. 테스트 편은 정식 회차 카드에 배지로 함께 보인다 · 대표님I: 테스트만 진행
  client('h', '대표님H');
  reel('h', 1, { round: '테스트', start: off(-20), end: off(-4), topic: '첫 방문 안내', script: off(-18), shoot: off(-14), upload: off(-7), editor: '편집자1', st: { script: OK, shoot: OK, edit: OK, upload: OK } });
  for (i = 2; i <= 5; i += 1) reel('h', i, { round: '1월분', start: off(-3), end: off(27), topic: ['예약 방법', '준비물 정리', '자주 묻는 질문', '이용 후기'][i - 2], script: off(3), shoot: off(6), upload: off(9 + i * 3) });
  // 실제로 한 날의 기록(시작·완료를 누른 날·실제 완료일). 릴스37은 예정일보다 늦었고, 대표님D 릴스04는 아직 편집 중이고, 대표님H 테스트 편은 회차 종료일도 넘겨 올렸다
  function past(id, days) {
    tasks.forEach(function (t) {
      var x = t.parent_id === id && days[t.step];
      if (x) t.history = (x[0] ? [{ k: 's', d: off(x[0]) }] : []).concat([{ k: 'd', d: off(x[1]) }, { k: 'c', d: off(x[1]) }]);
    });
  }
  past('a-r37', { script: [-29, -25], shoot: [0, -21], edit: [-18, -12], upload: [0, -7] });
  past('d-r4', { script: [-9, -8], shoot: [0, -6] });
  past('h-r1', { script: [-20, -17], shoot: [0, -14], edit: [-11, -5], upload: [0, -2] });
  client('i', '대표님I');
  reel('i', 1, { round: '테스트', start: off(-6), end: off(24), topic: '가게 소개', script: off(-4), shoot: off(2), upload: off(6), st: { script: OK } });
  clients[clients.length - 1].check_status = '테스트 진행';
  // 대표님Z: 등록만 하고 회차가 없음. 대표님 카드의 첫 회차 시작하기
  client('z', '대표님Z');
  // 분야별 공통 샘플 원고. 회차에 넣기 전에는 할 일에 나오지 않는다
  var fields = [{ name: '분야가' }, { name: '분야나' }, { name: '분야다' }];
  var pool = [['분야가', 1, '아침 스트레칭 순서', OK], ['분야가', 2, '의자에서 하는 운동', OK], ['분야가', 3, '목 풀어 주는 방법', '진행 중'], ['분야나', 1, '계약서 확인할 점', OK], ['분야나', 2, '', '대기']].map(function (x, n) {
    return { id: 'smp' + n, field: x[0], no: x[1], topic: x[2], script: x[3], steps: x[3] === '대기' ? [] : ['원고작성 ' + x[3]], used: '' };
  });
  function fieldList() {
    return fields.map(function (f) {
      var own = pool.filter(function (x) { return x.field === f.name; });
      var left = own.filter(function (x) { return !x.used; }).length;
      return { name: f.name, left: left, used: own.length - left, hidden: !!f.hidden };
    });
  }
  function record(key, id, start, st) { tasks.push({ id: key + tasks.length, title: '기록', client_id: id, client_name: '', step: 'etc', status: st || OK, due: '', gen_key: key + ':' + id + ':' + start, parent_id: '' }); }
  record('settle', 'g', off(-38));
  record('extend', 'g', off(-7));
  tasks.push({ id: 'one0', title: '썸네일 문구 정리', client_id: 'b', client_name: '대표님B', step: 'etc', status: '대기', due: off(2), assignee: '미배정', gen_key: 'manual:0', parent_id: '', notion_url: '' });
  // 노션에만 있고 화면에 없는 릴스
  var outside = { e: [{ id: 'e-r5', no: 5, topic: '예약 문의 답변', round: '1회차', round_start: off(-2), round_end: off(28), status: '대기', steps: 4 }] };

  function driveState() {
    return Object.keys(files).map(function (id) {
      var f = files[id];
      return { ids: STEPS.map(function (s) { return id.replace(/-/g, '') + s[0]; }), folder: { name: f.name, url: link(id) }, maybe: !!f.maybe, editing: false, done: false, script: null, shoot: f.shoot || null, edit: f.edit || null, 'final': null };
    });
  }
  var asks = [{ id: 'demo-cal-1', title: '대표님E 촬영', date: off(4), time: '14:00', client_id: 'e', tasks: [1, 2, 3, 4].map(function (n) { return 'e-r' + n + '-shoot'; }) }];
  // `약속` 캘린더에 적힌 촬영 일정. 한 달 넘은 일정은 끝난 릴스의 촬영이라 긴급태스크에서 묻지 않는다
  var booked = [
    { id: 'demo-cal-1', client_id: 'e', title: '대표님E 촬영', date: off(4), time: '14:00' },
    { id: 'demo-cal-2', client_id: 'a', title: '대표님A 촬영', date: off(-22), time: '10:30' },
    { id: 'demo-cal-3', client_id: 'a', title: '대표님A 2차 촬영 (스튜디오)', date: off(-50), time: '' },
    { id: 'demo-cal-4', client_id: 'd', title: '대표님D 촬영', date: off(5), time: '11:00' }
  ];
  function byId(id) { return tasks.filter(function (t) { return t.id === id; })[0]; }
  function fail(text) { return { ok: false, error: text }; }

  // 제목에 번호가 없는 노션 페이지. 회차에 넣으면 번호가 붙는다
  var loose = [{ id: 'z-loose', client_id: 'z', title: '첫 상담에서 자주 묻는 것', topic: '' }];
  function noOf(t) { return Number((/^릴스\s*_?\s*(\d+)/.exec(t.title) || [])[1] || 0); }
  function lastNo(id, key) { return Math.max.apply(null, [0].concat(tasks.filter(function (t) { return t.client_id === id && !t.parent_id && t.gen_key.indexOf(key + ':') !== 0 && (t.round_start || t.status === OK) && !/테스트/.test(t.round); }).map(noOf))); }
  function extend(b) {
    var key = 'round:' + b.client_id + ':' + b.start;
    var mine = tasks.filter(function (t) { return t.gen_key.indexOf(key + ':') === 0 && /:parent$/.test(t.gen_key); });
    if (b['do'] === 'skip') {
      record('extend', b.client_id, b.start);
      return { ok: true };
    }
    var bill = tasks.filter(function (t) { return t.gen_key === 'settle:' + b.client_id + ':' + b.start; })[0];
    if (b['do'] === 'unpaid') { if (!bill) record('settle', b.client_id, b.start, '대기'); return { ok: true }; }
    if (b['do'] === 'settle' && bill) { bill.status = OK; return { ok: true }; }
    if (b['do'] === 'bill') {
      if (!bill) { record('settle', b.client_id, b.start, '대기'); bill = tasks[tasks.length - 1]; }
      bill.status = b.paid ? OK : '대기'; bill.amount = b.amount === '' ? null : Number(b.amount);
      return { ok: true };
    }
    if (b['do'] === 'period') {
      if (tasks.some(function (t) { return t.client_id === b.client_id && t.round_start && t.round_start !== b.start && t.round_start <= b.to && t.round_end >= b.from; })) return fail('바꾸려는 기간이 다른 회차와 겹쳐요.');
      tasks.forEach(function (t) {
        if (t.client_id === b.client_id && t.round_start === b.start) { t.round_start = b.from; t.round_end = b.to; }
        t.gen_key = t.gen_key.replace(new RegExp('^(settle|stop|insight|round):' + b.client_id + ':' + b.start), '$1:' + b.client_id + ':' + b.from);
      });
      return { ok: true };
    }
    if (b['do'] === 'rename') {
      var rc = clients.filter(function (c) { return c.id === b.client_id; })[0];
      if (clients.some(function (c) { return c !== rc && c.name === b.to; })) return fail('‘' + b.to + '’ 대표님이 이미 있어요. 다른 이름을 써 주세요.');
      rc.name = b.to;
      tasks.forEach(function (t) { if (t.client_id === rc.id) t.client_name = b.to; });
      return { ok: true, name: b.to };
    }
    if (b['do'] === 'expire') { clients.filter(function (c) { return c.id === b.client_id; })[0].check_status = '계약만료'; return { ok: true }; }
    if (b['do'] === 'price') { clients.filter(function (c) { return c.id === b.client_id; })[0].price = b.amount === '' ? null : Number(b.amount); return { ok: true }; }
    if (b['do'] === 'stop' || b['do'] === 'resume') {
      tasks = tasks.filter(function (t) { return t.gen_key !== 'stop:' + b.client_id + ':' + b.start; });
      tasks.forEach(function (t) {
        var top = t.parent_id ? byId(t.parent_id) : t;
        if (!top || top.client_id !== b.client_id || top.round_start !== b.start) return;
        if (b['do'] === 'stop' && t.status !== OK && t.status !== '대기') { t.held = t.status; t.status = '대기'; }
        if (b['do'] === 'stop' && t === top && t.round_end > off(0)) { t.ended = t.round_end; t.round_end = b.start > off(0) ? b.start : off(0); }
        if (b['do'] === 'resume' && t.ended) { t.round_end = t.ended; t.ended = ''; }
        if (b['do'] === 'resume' && t.held) { if (t.status === '대기') t.status = t.held; t.held = ''; }
      });
      if (b['do'] === 'stop') record('stop', b.client_id, b.start, '대기');
      return { ok: true };
    }
    if (b['do'] === 'remove') {
      var gone = tasks.filter(function (t) { return t.client_id === b.client_id && t.round_start === b.start && /_마감$/.test(t.title); });
      tasks = tasks.filter(function (t) { return !gone.some(function (g) { return !b.keep && (g === t || g.id === t.parent_id); }) && !/^(settle|stop|insight):/.test(t.gen_key) || !/^(settle|stop|insight):/.test(t.gen_key) && !gone.length || /^(settle|stop|insight):/.test(t.gen_key) && t.gen_key.split(':').slice(1).join(':') !== b.client_id + ':' + b.start; });
      gone.filter(function (g) { return g.sample_field; }).forEach(function (g) {
        pool.forEach(function (x) { if (x.used === g.id) x.used = ''; });
        tasks = tasks.filter(function (t) { return t.id !== g.id && t.parent_id !== g.id; });
      });
      if (b.keep) gone.forEach(function (g) { Object.assign(g, { round: '', round_start: '', round_end: '', due: '', gen_key: '' }); });
      return { ok: true, reels: gone.length };
    }
    if (b['do'] === 'settle' || b['do'] === 'insight') { record(b['do'], b.client_id, b.start); return { ok: true }; }
    if (b['do'] === 'spare') {
      var tops = tasks.filter(function (t) { return t.client_id === b.client_id && /_마감$/.test(t.title); });
      var free = tops.filter(function (t) { return !t.round_start && t.status !== OK; });
      function info(t) {
        return { id: t.id, no: noOf(t), numbered: /^릴스\d/.test(t.title), title: t.title, topic: t.topic, why: '', upload: t.due, steps: tasks.filter(function (k) { return k.parent_id === t.id && k.status !== '대기'; }).map(function (k) { return k.title + ' ' + k.status; }) };
      }
      return { ok: true, next: lastNo(b.client_id, key) + 1, reels: free.map(info).filter(function (x) { return !x.why; }).concat(loose.filter(function (x) { return x.client_id === b.client_id; }).map(info)), locked: free.map(info).filter(function (x) { return x.why; }),
        samples: pool.filter(function (x) { return !x.used && !fields.some(function (f) { return f.name === x.field && f.hidden; }); }),
        field: (tops.filter(function (t) { return t.sample_field; }).pop() || {}).sample_field || (clients.filter(function (c) { return c.id === b.client_id; })[0] || {}).sample_field || '' };
    }
    if (b['do'] === 'reels') {
      if (mine.length) return { ok: true, created: 0 };
      var old = tasks.filter(function (t) { return t.client_id === b.client_id && /_마감$/.test(t.title); });
      var no = lastNo(b.client_id, key);
      var round = Math.max.apply(null, [0].concat(old.map(function (t) { return parseInt(t.round, 10) || 0; }))) + 1;
      var name = b.test ? '테스트' : round + '회차';
      clients.forEach(function (c) { if (c.id === b.client_id) c.check_status = b.test ? '테스트 진행' : '진행 중'; });
      b.uploads.forEach(function (d, n) {
        var at = b.test ? 0 : no + n + 1;
        var old = byId((b.use || [])[n]);
        var bare = loose.filter(function (x) { return x.id === (b.use || [])[n]; })[0];
        var smp = pool.filter(function (x) { return x.id === (b.use || [])[n]; })[0];
        if (smp) {
          smp.used = reel(b.client_id, at, { round: name, start: b.start, end: b.end, topic: smp.topic, script: b.script, shoot: b.shoot, upload: d, key: key + ':' + pad(n + 1), st: { script: smp.script } });
          byId(smp.used).sample_field = smp.field;
          return;
        }
        if (old) {
          Object.assign(old, { title: '릴스' + pad(at) + '_마감', round: name, round_start: b.start, round_end: b.end, due: d, gen_key: key + ':' + pad(n + 1) + ':parent' });
          tasks.forEach(function (k) {
            if (k.parent_id !== old.id || k.status === OK) return;
            k.due = { script: b.script, shoot: b.shoot && b.time ? b.shoot + 'T' + b.time + ':00+09:00' : b.shoot, edit: '', upload: d }[k.step];
            if (k.assignee === '미배정') { k.assignee = (b.who || {})[k.step] || '미배정'; k.assignee_ids = (b.people || {})[k.step] || []; }
          });
          return;
        }
        var id = reel(b.client_id, at, { topic: bare ? bare.title : '', round: name, start: b.start, end: b.end, script: b.script, shoot: b.shoot && b.time ? b.shoot + 'T' + b.time + ':00+09:00' : b.shoot, upload: d, key: key + ':' + pad(n + 1) });
        loose = loose.filter(function (x) { return x !== bare; });
        STEPS.forEach(function (s) { Object.assign(byId(id + '-' + s[0]), { assignee: (b.who || {})[s[0]] || '미배정', assignee_ids: (b.people || {})[s[0]] || [] }); });
      });
      return { ok: true, created: b.uploads.length * 5 };
    }
    if (b['do'] === 'folders') {
      return { ok: true, folders: mine.map(function (t) {
        var n = Number(/\d+/.exec(t.title)[0]);
        t.folder_url = t.folder_url || link(t.id);
        files[t.id] = files[t.id] || { name: pad(n) + '_' + (t.topic || '주제미정') };
        return { id: t.id, no: n, name: files[t.id].name, url: t.folder_url };
      }) };
    }
    if (b['do'] === 'shoots') return { ok: true, configured: true, events: booked.filter(function (e) { return e.client_id === b.client_id; }).sort(function (x, y) { return x.date + x.time < y.date + y.time ? -1 : 1; }) };
    (b.shoots || []).forEach(function (s) {
      var due = byId(s.id).due, d = due.slice(0, 10), hit = booked.filter(function (e) { return s.event ? e.id === s.event : e.client_id === b.client_id && e.date === d; })[0];
      if (hit) hit.linked = true;
      else booked.push({ id: 'demo-new-' + booked.length, client_id: b.client_id, title: '[촬영] ' + byId(s.id).client_name, date: d, time: due.slice(11, 16), linked: true });
    });
    mine.forEach(function (t) { t.calendar_linked = true; });
    return { ok: true, created: mine.length + 2, linked: 0, moved: 0 };
  }
  // 계약이 끝난 대표님: 대표님 탭 아래 '계약만료' 묶음에만 보인다
  client('z', '대표님G (1차 계약 · 마감)');
  clients[clients.length - 1].check_status = '계약만료';
  // 계약 시작일부터 고른 종료일까지(안 고르면 한 달). 실제 계산(api/_notion.js planMonth)을 흉내만 낸다
  function monthOf(b, n) {
    var st = b.contract_start || today;
    var shoot = b.shoot_date || off(9, st);
    var end = b.contract_end || off(29, st);
    var gap = Math.max(1, Math.floor(((Date.parse(end) - Date.parse(shoot)) / 86400000 - 3) / b.monthly_count));
    return { round: '1회차', start: st, end: end, script: off(3, st), shoot: shoot, upload: off(3 + n * gap, shoot) };
  }
  // 등록 1단계: 대표님 행에 편수와 계약 기간만 적는다
  function firstStep(c, b) { c.monthly_count = b.monthly_count; c.contract_start = b.contract_start; c.period = b.contract_start + ' ~ ' + b.contract_end; }
  function answer(path, method, b, query) {
    if (path === '/api/state') return { ok: true, configured: true, clients: clients, tasks: tasks, people: [{ id: 'demo-guest-1', name: '게스트1 (예시)' }, { id: 'demo-guest-2', name: '게스트2 (예시)' }], editors: ['편집자1', '편집자2', '편집자3'], fetched_at: new Date().toISOString() };
    if (!google && path === '/api/drive') return { ok: true, configured: false, reels: [] };
    if (!google && path === '/api/check') return { ok: true, configured: false, changed: { edit: 0, date: 0 }, errors: [], asks: [] };
    if (path === '/api/drive') return { ok: true, configured: true, reels: driveState(), missing: [] };
    if (path === '/api/check') {
      return { ok: true, configured: true, changed: { edit: 0, date: 0 }, errors: [], asks: asks.map(function (a) {
        if (!a.tasks.some(function (id) { return byId(id).due.slice(0, 10) === a.date; })) return a;
        return Object.assign({}, a, { more: true, tasks: a.tasks.filter(function (id) { return !byId(id).due; }) });
      }).filter(function (a) { return a.tasks.length; }) };
    }
    if (path === '/api/extend' && b['do'] === 'notshoot') { asks = asks.filter(function (a) { return a.id !== b.event; }); return { ok: true }; }
    if (path === '/api/extend') return extend(b);
    if (path === '/api/connect') {
      var who = b.client_id || query.get('client_id');
      if (method === 'GET') return { ok: true, reels: outside[who] || [] };
      outside[who].forEach(function (r) { reel(who, r.no, { round: r.round, start: r.round_start, end: r.round_end, topic: r.topic }); });
      delete outside[who];
      return { ok: true, connected: b.ids.length };
    }
    if (path === '/api/tasks' && method === 'PATCH') {
      var t = byId(b.id);
      if (!t) return fail('해당 할 일을 찾지 못했어요.');
      if (b.assignee !== undefined || b.editor !== undefined) {
        if (b.assignee !== undefined) { t.assignee = b.assignee; t.assignee_ids = b.people || []; }
        if (b.editor !== undefined) t.editor = b.editor;
        if (b.start && t.status === '대기') { log(t, '진행 중'); t.status = '진행 중'; }
      } else if (b.actual !== undefined) {
        if (t.status !== OK || b.actual > today) return fail('오늘까지의 날짜를 골라 주세요.');
        t.history = (t.history || []).filter(function (h) { return h.k !== 'c'; });
        log(t, OK, false, b.actual);
        return { ok: true, history: t.history };
      } else if (b.status) { if (b.done > today) return fail('오늘까지의 날짜를 골라 주세요.'); log(t, b.status, b.undo, b.status === OK && b.done); t.status = b.status; if (b.seen) t.edit_seen = b.seen; if (b.status === '수정 중') t.feedback_at = today;
        var topRow = t.step === 'upload' && byId(t.parent_id);
        if (topRow) { topRow.status = b.status === OK ? OK : topRow.status === OK ? (b.undo && b.parent) || '진행 중' : topRow.status; return { ok: true, parent: topRow.status, history: t.history }; }
        return { ok: true, history: t.history }; }
      else {
        if (t.status === OK && (t.step === 'edit' || b.due > today)) return fail('오늘까지의 날짜를 골라 주세요.');
        t.due = b.time ? b.due + 'T' + b.time + ':00+09:00' : b.due;
        if (t.step === 'upload' && byId(t.parent_id)) byId(t.parent_id).due = b.due;
      }
      return { ok: true };
    }
    if (path === '/api/tasks') {
      tasks.push({ id: 'one' + tasks.length, title: b.title, client_id: b.client_id || '', client_name: b.client_name || '공통', step: 'etc', status: '대기', due: b.due, assignee: b.assignee, assignee_ids: b.people || [], gen_key: 'single:' + tasks.length, parent_id: '', notion_url: '' });
      return { ok: true };
    }
    if (path === '/api/fields') {
      var fd = fields.filter(function (f) { return f.name === b.name; })[0];
      if (b['do'] === 'add') { if (fd) return fail('이미 있는 분야예요.'); if (!b.name) return fail('분야 이름을 입력해 주세요.'); fields.push({ name: b.name }); }
      if (b['do'] === 'hide' || b['do'] === 'show') fd.hidden = b['do'] === 'hide';
      if (b['do'] === 'remove') fields = fields.filter(function (f) { return f !== fd; });
      if (b['do'] === 'rename') { pool.forEach(function (x) { if (x.field === fd.name) x.field = b.to; }); fd.name = b.to; }
      return { ok: true, fields: fieldList() };
    }
    if (path === '/api/clients' && method === 'GET') return { ok: true, candidates: waiting };
    if (path === '/api/clients' && method === 'POST' && b.link_id) {
      var w = waiting.filter(function (x) { return x.id === b.link_id; })[0];
      if (!w) return fail('고른 대표님을 노션 클라이언트 DB에서 찾지 못했어요. 목록을 새로 불러와 주세요.');
      waiting = waiting.filter(function (x) { return x !== w; });
      client(w.id, w.name);
      var lc = clients[clients.length - 1];
      lc.linked = true;
      lc.monthly_count = b.monthly_count;
      if (b.client_only) { firstStep(lc, b); return { ok: true, client_page_id: w.id, created_client: false, linked_client: true, created_tasks: 0 }; }
      if (b.field) { lc.sample_field = b.field; return { ok: true, client_page_id: w.id, created_client: false, linked_client: true, created_tasks: 0 }; }
      for (var ln = 0; ln < b.monthly_count; ln += 1) {
        reel(w.id, ln + 1, monthOf(b, ln));
      }
      return { ok: true, client_page_id: w.id, created_client: false, linked_client: true, created_tasks: b.monthly_count * 4 };
    }
    if (path === '/api/clients' && method === 'POST') {
      var same = waiting.filter(function (x) { return x.name.replace(/\s*\(.*$/, '') === b.name; });
      if (!b.force && same.length) return { ok: false, exists: true, match: same.map(function (x) { return { id: x.id, name: x.name }; }), error: '노션에 ‘' + b.name + '’ 대표님이 이미 있어요. 새로 만들면 겹쳐요. 아래 버튼으로 그 행과 연결하시거나, 그래도 새로 만들려면 한 번 더 눌러 주세요.' };
      if (b.field) { client('n' + clients.length, b.name); clients[clients.length - 1].sample_field = b.field; clients[clients.length - 1].monthly_count = b.monthly_count; return { ok: true, client_page_id: clients[clients.length - 1].id, created_client: true, created_tasks: 0 }; }
      if (!b.force && clients.some(function (c) { return c.name === b.name; })) return { ok: false, exists: true, error: '노션에 ‘' + b.name + '’ 대표님이 이미 있어요. 새로 만들면 겹쳐요. 그래도 만들려면 한 번 더 눌러 주세요.' };
      var id = 'n' + clients.length;
      client(id, b.name);
      if (b.client_only) { firstStep(clients[clients.length - 1], b); return { ok: true, client_page_id: id, created_client: true, created_tasks: 0 }; }
      for (var n = 0; n < b.monthly_count; n += 1) {
        reel(id, n + 1, monthOf(b, n));
      }
      return { ok: true, created_client: true, created_tasks: b.monthly_count * 4 };
    }
    if (path === '/api/clients') {
      var gone = query.get('id');
      clients = clients.filter(function (c) { return c.id !== gone; });
      tasks = tasks.filter(function (x) { return x.client_id !== gone; });
      return { ok: true };
    }
    return fail('테스트에서는 지원하지 않는 요청이에요.');
  }

  window.fetch = function (url, opts) {
    var u = new URL(url, location.href);
    var o = opts || {};
    // 실제처럼 잠깐 기다리고, 화면이 데이터를 직접 고치지 못하게 복사해서 준다
    return new Promise(function (ok) {
      setTimeout(function () {
        var j = JSON.stringify(answer(u.pathname, (o.method || 'GET').toUpperCase(), o.body ? JSON.parse(o.body) : {}, u.searchParams));
        ok(new Response(j, { status: JSON.parse(j).ok ? 200 : 400, headers: { 'Content-Type': 'application/json' } }));
      }, /state|drive/.test(u.pathname) ? 80 : 350);
    });
  };
  // 가상 데이터의 노션·드라이브 주소는 실제로 없으므로 열지 않는다
  var note;
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[target="_blank"]');
    if (!a) return;
    e.preventDefault();
    e.stopPropagation();
    note.textContent = '실제 화면에서는 ‘' + a.textContent.replace(/\s*↗\s*$/, '').trim() + '’이(가) 새 창으로 열려요.';
    clearTimeout(note.timer);
    note.timer = setTimeout(function () { note.textContent = BASE; }, 3500);
  }, true);
  var BASE = '테스트 미리보기 · 가상 데이터라 실제로 저장되지 않아요';
  document.addEventListener('DOMContentLoaded', function () {
    document.title = '테스트 미리보기 · ' + document.title;
    var bar = document.createElement('div');
    bar.setAttribute('role', 'status');
    bar.style.cssText = 'display:flex;flex-wrap:wrap;align-items:center;justify-content:center;gap:4px 12px;padding:8px 14px;background:#111317;color:#fff;font-size:13px;font-weight:600;text-align:center';
    note = document.createElement('span');
    note.textContent = BASE;
    var out = document.createElement('a');
    out.href = './';
    out.textContent = '실제 화면으로';
    out.style.cssText = 'color:#fff;text-decoration:underline';
    bar.appendChild(note);
    bar.appendChild(out);
    document.body.insertBefore(bar, document.body.firstChild);
  });
})();
