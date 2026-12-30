'use strict';
// Тексты с диска вставляются только через textContent: в них могут быть чужие строки.
const $ = s => document.querySelector(s), DAY = 864e5, NS = 'http://www.w3.org/2000/svg';
let data = null, opened = new Set(), procs = null, procsError = '', find = '', busy = new Set();
// выбранные вкладки и фильтры переживают обновление страницы данными
const pick = { work: 'sessions', projects: 'all', models: 'all', skills: 'all', used: false };

// настройки вида лежат в браузере; если хранилище недоступно, работаем без них
const store = {
  get(k) { try { return localStorage.getItem('desk.' + k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem('desk.' + k, v); } catch { /* не запомним, и только */ } },
};

function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) if (v != null && v !== false) k.startsWith('on') ? e.addEventListener(k.slice(2), v) : e.setAttribute(k, v === true ? '' : v);
  e.append(...kids.flat(9).filter(k => k != null && k !== false && k !== ''));
  return e;
}
function svg(tag, attrs = {}, ...kids) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  e.append(...kids);
  return e;
}
const ICONS = {
  home: 'M3 11.5 12 4l9 7.5M5.5 10v10h13V10', tasks: 'M4 5h5v14H4zM10.5 5h5v9h-5zM17 5h3v6h-3z', work: 'M3 12h4l3-7 4 14 3-7h4',
  models: 'M12 3 20 7.5v9L12 21l-8-4.5v-9zM4 7.5l8 4.5 8-4.5M12 12v9', skills: 'M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3zM5 17a3 3 0 0 1 3-3h11', stack: 'M12 4 21 9l-9 5-9-5zM3 14l9 5 9-5',
  search: 'M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13M15.5 15.5 20 20', bell: 'M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15zM10 20.5h4', menu: 'M4 7h16M4 12h16M4 17h16',
  sun: 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8M12 2v2.5M12 19.5V22M2 12h2.5M19.5 12H22M5 5l1.8 1.8M17.2 17.2 19 19M19 5l-1.8 1.8M6.8 17.2 5 19', moon: 'M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5',
  auto: 'M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16M12 4v16M12 8h6.5M12 12h8M12 16h6.5',
};
const icon = n => svg('svg', { class: 'ic', viewBox: '0 0 24 24', 'aria-hidden': 'true' }, svg('path', { d: ICONS[n] }));

// ---- слова и числа
const STATUS = { ok: ['Успешно', '✓'], error: ['Ошибка', '!'], waiting: ['Ждёт вас', '?'], running: ['Идёт', ''], late: ['Не запустился', '!'], never: ['Ещё не запускался', ''], off: ['Выключен', ''], idle: ['Открыта', ''], active: ['В работе', ''], you: ['Нужны вы', '?'], open: ['Не начато', ''],
  lost: ['Нет связи', ''], limit: ['Тревога', '!'],
  works: ['Проверена', '✓'], untested: ['Не проверена', ''], bad: ['Не подходит', '!'], missing: ['Нет на диске', '!'] };
const status = (s, text) => el('span', { class: 'st ' + s }, el('i', { 'aria-hidden': 'true' }, STATUS[s][1]), text || STATUS[s][0]);
const plural = (n, a, b, c) => { const x = n % 100, y = n % 10; return x > 10 && x < 20 ? c : y === 1 ? a : y > 1 && y < 5 ? b : c; };
const num = n => n.toLocaleString('ru-RU');
const short = n => n >= 1e6 ? (n / 1e6).toFixed(1).replace('.', ',') + ' млн' : n >= 1e4 ? Math.round(n / 1e3) + ' тыс.' : num(n);
const usd = x => x == null ? '—' : x === 0 ? '0 $' : x < 0.01 ? 'меньше 0,01 $' : x.toFixed(2).replace('.', ',') + ' $';
const size = b => b >= 2 ** 30 ? (b / 2 ** 30).toFixed(1).replace('.', ',') + ' ГБ' : Math.round(b / 2 ** 20) + ' МБ';
const time = d => d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
function when(s) {
  if (!s) return '—';
  const d = new Date(s), n = new Date(), days = Math.round((new Date(d).setHours(0, 0, 0, 0) - new Date(n).setHours(0, 0, 0, 0)) / DAY);
  const name = { 0: 'сегодня', '-1': 'вчера', 1: 'завтра' }[days];
  return (name || d.toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' })) + ', ' + time(d);
}
const lasted = s => s == null ? '—' : s < 60 ? 'до минуты' : s < 3600 ? Math.round(s / 60) + ' мин' : Math.floor(s / 3600) + ' ч ' + Math.round(s % 3600 / 60) + ' мин';
const since = s => s ? lasted(Math.max(0, (Date.now() - new Date(s)) / 1000)) : '—';
function until(s) {
  const m = Math.round((new Date(s) - Date.now()) / 6e4);
  return m < 1 ? 'сейчас' : m < 60 ? `через ${m} мин` : m < 1440 ? `через ${Math.round(m / 60)} ч` : `через ${Math.round(m / 1440)} дн.`;
}
const DAYS = ['по воскресеньям', 'по понедельникам', 'по вторникам', 'по средам', 'по четвергам', 'по пятницам', 'по субботам'];
function schedule(s) {
  const m = /^(\d+) (\d+) \* \* (\*|\d)$/.exec(s || '');
  return m ? (m[3] === '*' ? 'каждый день' : DAYS[m[3] % 7]) + ' в ' + m[2] + ':' + m[1].padStart(2, '0') : s || 'нет';
}
const link = p => '#/p/' + encodeURIComponent(p);
const total = p => (p.tasks || []).reduce((s, t) => ({ done: s.done + t.done, total: s.total + t.total, active: s.active + t.active, you: s.you + t.you }), { done: 0, total: 0, active: 0, you: 0 });

// ---- лента запусков за 30 дней: каждая чёрточка один запуск, кружок справа следующий по расписанию
function strip(agent) {
  const W = 420, now = Date.now(), from = now - 30 * DAY, x = t => 6 + (t - from) / (30 * DAY) * 350, y0 = 22;
  const runs = agent.runs.filter(r => new Date(r.started) >= from);
  const s = svg('svg', { class: 'strip', viewBox: `0 0 ${W} 38`, role: 'img', 'aria-label': `${agent.name}: за 30 дней запусков ${runs.length}, успешных ${agent.ok30}` },
    svg('line', { class: 'axis', x1: 6, x2: W - 6, y1: y0, y2: y0 }));
  const label = (at, t, anchor) => { const e = svg('text', { x: at, y: 36, 'text-anchor': anchor }); e.textContent = t; s.append(e); };
  label(6, '30 дней назад', 'start'); label(x(now), 'сейчас', 'middle');
  s.append(svg('line', { class: 'today', x1: x(now), x2: x(now), y1: 4, y2: 26 }));
  for (const r of [...runs].reverse()) {
    const at = x(new Date(r.started)), up = r.status === 'ok' ? 10 : 3;
    s.append(svg('line', { class: 't ' + r.status, x1: at, x2: at, y1: up, y2: y0 - 1 }));
  }
  if (agent.next) s.append(svg('circle', { class: 'next', cx: Math.min(W - 8, x(new Date(agent.next)) + 8), cy: y0 - 8, r: 5 }));
  const hit = svg('rect', { class: 'hit', x: 0, y: 0, width: W, height: 38 });
  hit.addEventListener('mousemove', e => {
    const at = (e.clientX - s.getBoundingClientRect().left) / s.getBoundingClientRect().width * W;
    const near = runs.map(r => [Math.abs(x(new Date(r.started)) - at), r]).sort((a, b) => a[0] - b[0])[0];
    if (agent.next && at > x(now) + 6) return tip(e, 'Следующий запуск\n' + when(agent.next));
    near && near[0] < 12 ? tip(e, [when(near[1].started), STATUS[near[1].status][0], near[1].models.join(', '), near[1].models.length && '≈ ' + usd(near[1].usd), near[1].status === 'error' && (near[1].hint || near[1].note)].filter(Boolean).join('\n')) : tip();
  });
  hit.addEventListener('mouseleave', () => tip());
  s.append(hit);
  return s;
}
function tip(e, text) {
  const t = $('#tip');
  t.hidden = !text;
  if (!text) return;
  t.textContent = text;
  t.style.left = Math.min(e.clientX + 14, innerWidth - t.offsetWidth - 8) + 'px';
  t.style.top = Math.min(e.clientY + 14, innerHeight - t.offsetHeight - 8) + 'px';
}

// ---- управление: каждое действие проверяет и выполняет сервер, список действий в desk/control.py
function say(text, bad) {
  const t = $('#say');
  t.textContent = text; t.className = bad ? 'bad' : ''; t.hidden = false;
  clearTimeout(say.timer);
  say.timer = setTimeout(() => { t.hidden = true; }, bad ? 12000 : 5000);
}
function confirmAsk(text, yes, danger) {
  const d = $('#ask'), ok = $('#askyes');
  $('#asktext').textContent = text;
  ok.textContent = yes; ok.className = 'act solid' + (danger ? ' danger' : '');
  d.returnValue = '';
  d.showModal();
  return new Promise(done => d.addEventListener('close', () => done(d.returnValue === 'yes'), { once: true }));
}
async function act(action, targets, done, ask, yes, kind) {
  targets = [].concat(targets);
  if (ask && !await confirmAsk(ask, yes, kind === 'danger')) return;
  const id = action + targets[0];
  if (busy.has(id)) return;
  busy.add(id); draw();
  let error = null;
  try {
    for (const target of targets) {
      const r = await fetch('/api/action', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Desk-Token': data.token }, body: JSON.stringify({ action, target }) });
      error = (await r.json()).error || error;
    }
  } catch { error = 'Нет связи с пультом'; }
  busy.delete(id);
  say(error ? 'Не получилось: ' + error : done, !!error);
  draw();
  await Promise.all([load(), onProcesses() && loadProcesses()]);
}
const button = (text, action, target, done, ask, kind) => {
  const on = busy.has(action + [].concat(target)[0]);
  return el('button', { class: 'act ' + (kind || ''), type: 'button', disabled: on, onclick: () => act(action, target, done, ask, text, kind) }, on ? 'Выполняю…' : text);
};
// что можно сделать с задачей планировщика: общий список для кнопок и для палитры команд
function taskActions(a) {
  if (!a.task) return [];
  const n = `«${a.name}»`;
  if (a.paused) return [['Возобновить', 'resume', a.task, n + ' снова работает по расписанию']];
  return [a.working ? ['Остановить', 'stop', a.task, n + ': остановлено', `Остановить ${n} сейчас? Незаконченная работа оборвётся, расписание останется.`, 'danger'] : ['Запустить', 'run', a.task, n + ': запущено'],
    ['Пауза', 'pause', a.task, n + ' на паузе', a.always ? `Поставить ${n} на паузу? Программа остановится и сама не запустится.` : `Поставить ${n} на паузу? По расписанию запусков не будет, пока вы не нажмёте «Возобновить».`]];
}
const taskButtons = a => a.task ? el('div', { class: 'acts' }, taskActions(a).map(x => button(...x))) : null;
// Задачами приложения Claude управляет только само приложение: открываем в нём новую сессию с готовой просьбой
const askClaude = text => 'claude://code/new?q=' + encodeURIComponent(text);
function agentButtons(a) {
  if (a.app_task) return el('div', { class: 'acts' }, a.paused ? null : el('a', { class: 'act', href: askClaude(`Запусти сейчас мою запланированную задачу ${a.app_task} и скажи, началась ли она. Больше ничего не делай.`) }, 'Запустить в Claude'),
    el('a', { class: 'act', href: askClaude(a.paused ? `Включи мою запланированную задачу ${a.app_task}. Больше ничего в ней не меняй.` : `Поставь на паузу мою запланированную задачу ${a.app_task}: выключи её, но не удаляй. Больше ничего в ней не меняй.`) }, a.paused ? 'Возобновить в Claude' : 'Пауза в Claude'));
  const t = a.task && data.automations.find(x => x.task === a.task);
  return t ? [taskButtons(t), el('span', { class: 'small soft' }, 'Кнопки управляют задачей ' + a.task)] : null;
}

// ---- запуск и остановка агентов: здесь или на другой машине
const MODES = { auto: ['Работает сам, с проверкой', 'Агент работает сам, а Claude проверяет его действия и останавливает те, что считает опасными. Проверка не гарантия: важное держите в git.'],
  acceptEdits: ['Правит файлы, о командах спрашивает', 'Файлы правит сам. Перед командой остановится и спросит вас.'],
  plan: ['Сначала план', 'Прочитает проект и предложит план. Файлы не изменит, пока вы план не утвердите.'] };
const MODELS = { '': 'Как в настройках Claude', opus: 'Opus', sonnet: 'Sonnet', haiku: 'Haiku', fable: 'Fable' };
const option = (value, text, off) => el('option', { value, disabled: off }, text);
const place = () => data.places.find(p => p.name === $('#lplace').value);
function fill(select, items, want) {
  select.replaceChildren(...items);
  if (items.some(o => o.value === want && !o.disabled)) select.value = want;
}
function launchPlace(project) {
  const p = place();
  fill($('#lproject'), p.projects.map(x => option(x, x)), project || $('#lproject').value);
  fill($('#lmode'), p.modes.map(m => option(m, MODES[m][0])), $('#lmode').value || 'auto');
  launchHint();
}
function launchHint() {
  const p = place(), quiet = p.machine && !p.talk && $('#lmode').value !== 'auto';
  const l = data.limits, tight = l && data.alerts.some(a => a.id === 'five_hour' || a.id === 'week');
  $('#lhint').textContent = [(MODES[$('#lmode').value] || [])[1], place().projects.length ? '' : 'На этом компьютере нет папок проектов.', quiet ? `Отвечать агенту придётся на ${p.name}: ответы с пульта там не разрешены.` : '', tight ? `Лимит почти исчерпан: 5 часов ${l.five_hour}%, неделя ${l.week}%.` : ''].filter(Boolean).join(' ');
}
function openLaunch(project) {
  const d = $('#launch');
  if (d.open || !data.places) return;
  const ready = data.places.filter(p => !p.problem), has = ready.find(p => project && p.projects.includes(project)) || ready.find(p => !p.machine) || ready[0];
  fill($('#lplace'), data.places.map(p => option(p.name, p.name + (p.problem ? `: ${p.problem}` : ''), !!p.problem)), has && has.name);
  if (!has) return say('Запустить агента пока негде: ' + data.places.map(p => `${p.name}: ${p.problem}`).join('; '), true);
  fill($('#lmodel'), Object.entries(MODELS).map(([k, v]) => option(k, v)), '');
  $('#lerror').hidden = true;
  launchPlace(project);
  d.showModal();
  $('#lprompt').focus();
}
async function order(action, target) {
  try {
    const r = await fetch('/api/action', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Desk-Token': data.token }, body: JSON.stringify({ action, target: JSON.stringify(target) }) });
    return (await r.json()).error;
  } catch { return 'Нет связи с пультом'; }
}
async function launchGo(e) {
  e.preventDefault();
  const go = $('#lgo'), p = place(), project = $('#lproject').value;
  if (go.disabled) return;
  const fail = text => { $('#lerror').textContent = text; $('#lerror').hidden = !text; };
  if (!project) return fail('Выберите проект');
  if (!$('#lprompt').value.trim()) { fail('Напишите задание'); return $('#lprompt').focus(); }
  go.disabled = true; go.textContent = 'Запускаю…'; fail('');
  const error = await order('start', { machine: p.machine, project, prompt: $('#lprompt').value, model: $('#lmodel').value, mode: $('#lmode').value });
  go.disabled = false; go.textContent = 'Запустить';
  if (error) { fail('Не получилось: ' + error); return load(); }
  $('#lprompt').value = '';
  $('#launch').close();
  say(`Агент запущен: ${p.name}, ${project}`);
  // первое состояние агента появляется через несколько секунд
  await load(); setTimeout(load, 4000);
}
const newAgent = project => el('button', { class: 'act solid', type: 'button', onclick: () => openLaunch(project) }, 'Новый агент');
const titled = (left, project) => el('div', { class: 'titled' }, el('div', {}, left), newAgent(project));
const JOB = { done: 'Закончил', failed: 'Не справился', blocked: 'Ждёт вас' };
const sessionState = s => s.status === 'idle' && s.job === 'failed' ? status('error', JOB.failed) : s.status === 'idle' && s.job === 'done' ? status('ok', JOB.done) : status(s.status);
function sessionButtons(s) {
  if (s.machine && !s.stop) return goButton(s);
  const ask = `Остановить сессию «${s.name}»${s.machine ? ` на ${s.machine}` : ''} вместе с её субагентами?${s.status === 'idle' ? '' : ' Она сейчас работает, незаконченный шаг оборвётся.'} Разговор сохранится, его можно продолжить.`, done = `«${s.name}»: остановлено`;
  return el('div', { class: 'acts' }, goButton(s, true),
    s.machine ? button('Остановить', 'end', JSON.stringify({ machine: s.machine, session: s.session, name: s.name }), done, ask, 'danger') : button('Остановить', 'kill', s.key, done, ask, 'danger'));
}

// ---- окно агента: разговор, вопросы и ответ. Тексты живут только в этом окне, пока оно открыто
let talk = null;
const talkButton = s => s.talk ? el('button', { class: 'act' + (s.status === 'waiting' ? ' solid' : ''), type: 'button', onclick: () => openTalk(s) }, s.status === 'waiting' ? 'Ответить' : 'Прочитать') : null;
// куда ведёт сессия: [подпись, действие]. Место есть у каждой, поэтому любую можно нажать
function goes(s) {
  if (s.talk) return [s.status === 'waiting' ? 'Ответить' : 'Прочитать', () => openTalk(s)];
  if (s.open) return ['Открыть в Claude', () => { location.href = s.open; }];
  if (s.opener) return ['Открыть ' + s.opener, () => act('open', s.session, `Открываю ${s.opener}, вкладка появится через несколько секунд`)];
  return [s.status === 'waiting' ? 'Где ответить' : 'Как открыть', () => openWhere(s)];
}
const goButton = (s, brief) => el('button', { class: 'act' + (s.status === 'waiting' ? ' solid' : ''), type: 'button', disabled: busy.has('open' + s.session), title: goes(s)[0], onclick: goes(s)[1] }, brief && !s.talk && (s.open || s.opener) ? 'Открыть' : goes(s)[0]);
// вся карточка нажимается; кнопки и ссылки внутри неё работают сами
const clicks = (node, run) => {
  node.classList.add('goes');
  node.addEventListener('click', e => { if (!e.target.closest('a, button') && !String(getSelection())) run(); });
  return node;
};
// вопрос отсюда не показать: объясняем, где на него ответить
function openWhere(s) {
  const d = $('#talk'), p = (...x) => el('p', {}, ...x), code = x => el('pre', { tabindex: 0 }, x);
  if (d.open) return;
  talk = null;
  $('#tname').textContent = s.name;
  $('#tinfo').textContent = [s.machine || 'Этот компьютер', s.project, s.status === 'waiting' ? 'ждёт вашего ответа' : ''].filter(Boolean).join(' · ');
  $('#titems').replaceChildren(...!s.machine ? [p('Сессия открыта в окне терминала или в другой программе на этом компьютере. Ответьте в том окне.'),
    el('p', { class: 'small soft' }, 'Если сессию ведёт ваша программа, укажите её в разделе launchers файла my/agents.json, и отсюда она будет открываться одной кнопкой.')]
    : !s.job ? [p(`Сессия открыта в окне на ${s.machine}. Ответьте там или в приложении Claude, если для неё включён Remote Control.`)]
    : [p(`${s.machine} не разрешает читать разговоры агентов с этого пульта, поэтому вопрос здесь не показан.`),
      el('h3', {}, 'Ответить сейчас'), p(`На ${s.machine} откройте PowerShell, вставьте команду и выберите этого агента:`), code('& "$HOME\\.local\\bin\\claude.exe" agents'),
      el('h3', {}, 'Чтобы отвечать отсюда'), p(`На ${s.machine} в папке ConnDeck выполните команду и ответьте «да» на второй вопрос:`), code('.\\update.cmd'),
      p('Разрешение действует для агентов, запущенных после этого. Этого агента остановите и запустите заново.')]);
  $('#task').hidden = true; $('#tform').hidden = true; d.classList.add('short');
  d.showModal();
}
function openTalk(s) {
  const d = $('#talk');
  if (d.open) return;
  $('#tform').hidden = false; d.classList.remove('short');
  talk = { machine: s.machine || null, session: s.session, name: s.name || 'Без названия', project: s.project, seen: '', ask: null };
  $('#tname').textContent = talk.name;
  $('#titems').replaceChildren(el('p', { class: 'soft' }, talk.machine ? `Спрашиваю ${talk.machine}…` : 'Читаю разговор…'));
  $('#task').hidden = true; $('#task').replaceChildren(); $('#ttext').value = ''; $('#terror').hidden = true; $('#tterm').hidden = !!talk.machine;
  talkState(null);
  d.showModal();
  talkLoop(talk);
}
async function talkLoop(mine) {
  while (talk === mine && $('#talk').open) {
    await talkRead(mine);
    await new Promise(done => setTimeout(done, document.hidden ? 15000 : 4000));
  }
}
async function talkRead(mine) {
  let r;
  try {
    r = await (await fetch('/api/talk', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Desk-Token': data.token }, body: JSON.stringify({ machine: mine.machine, session: mine.session }) })).json();
  } catch { r = { error: 'Нет связи с пультом' }; }
  if (talk !== mine || !$('#talk').open) return;
  if (r.error) { $('#tinfo').textContent = 'Не прочитано: ' + r.error; return; }
  talkState(r);
  const text = JSON.stringify(r.items), box = $('#titems');
  if (text !== mine.seen) {
    const bottom = !mine.seen || box.scrollHeight - box.scrollTop - box.clientHeight < 60;
    mine.seen = text;
    box.replaceChildren(...r.items.length ? r.items.map(i => el('div', { class: i.who === 'step' ? 'step' : 'say ' + i.who }, i.text)) : [el('p', { class: 'soft' }, 'Агент ещё ничего не написал.')]);
    if (bottom) box.scrollTop = box.scrollHeight;
  }
  const ask = r.asks[0] || null;
  // открытый вопрос не перерисовываем: в нём уже могли выбрать ответ
  if ((ask && ask.id) !== mine.ask) { mine.ask = ask && ask.id; drawAsk(ask); }
}
function talkState(r) {
  const waiting = r && (r.asks.length || r.status === 'waiting'), busy = r && !waiting && r.status === 'busy', ready = r && !waiting && !busy;
  const state = !r ? 'открываю' : waiting ? 'ждёт вашего решения' : busy ? 'работает' : { failed: 'не справился', stopped: 'остановлен' }[r.state] || 'закончил, можно продолжить';
  $('#tinfo').textContent = [talk.machine || 'Этот компьютер', talk.project, state].filter(Boolean).join(' · ');
  $('#tlabel').textContent = waiting ? (r.asks.length ? 'Если отказываете, здесь можно написать причину' : 'На этот вопрос можно ответить только в терминале на той машине') : busy ? 'Написать можно, когда агент закончит' : 'Продолжить разговор: агент ответит в той же папке и с теми же правами';
  if (!$('#tsend').dataset.busy) $('#tsend').disabled = !ready;
}
async function talkSend(action, extra, good) {
  const mine = talk, fail = text => { $('#terror').textContent = text; $('#terror').hidden = !text; }, buttons = [$('#tsend'), ...document.querySelectorAll('#task button')];
  if ($('#tsend').dataset.busy) return;
  fail(''); $('#tsend').dataset.busy = '1'; buttons.forEach(b => { b.disabled = true; });
  const error = await order(action, { machine: mine.machine, session: mine.session, name: mine.name, ...extra });
  delete $('#tsend').dataset.busy; buttons.forEach(b => { b.disabled = false; });
  if (talk !== mine) return error && say('Не получилось: ' + error, true);
  if (error) fail('Не получилось: ' + error);
  else { $('#ttext').value = ''; say(good); if (action === 'decide') { $('#task').hidden = true; } }
  $('#tsend').disabled = true;  // состояние подскажет следующее чтение
  await talkRead(mine); load();
}
function drawAsk(a) {
  const box = $('#task');
  box.hidden = !a;
  if (!a) return box.replaceChildren();
  const groups = a.questions.map((q, n) => {
    const own = el('input', { type: 'text', 'aria-label': 'Свой ответ', placeholder: 'Или свой ответ', maxlength: 2000 });
    const options = q.options.map(o => [el('input', { type: q.many ? 'checkbox' : 'radio', name: 'q' + n }), o]);
    return { q, value: () => own.value.trim() || options.filter(([i]) => i.checked).map(([, o]) => o.label).join(', '),
      view: el('fieldset', {}, el('legend', {}, q.question), options.map(([i, o]) => el('label', {}, i, el('span', {}, el('b', {}, o.label), o.about ? ' ' + o.about : ''))), own) };
  });
  const decide = (allow, more, good) => talkSend('decide', { ask: a.id, allow, text: allow ? '' : $('#ttext').value, ...more }, good);
  const yes = a.questions.length ? 'Ответить' : a.tool === 'ExitPlanMode' ? 'Начинать' : 'Разрешить';
  const go = () => {
    const answers = Object.fromEntries(groups.map(g => [g.q.question, g.value()]));
    if (Object.values(answers).some(v => !v)) { $('#terror').textContent = 'Ответьте на все вопросы агента'; $('#terror').hidden = false; return; }
    decide(true, { answers }, 'Ответ отправлен агенту');
  };
  box.replaceChildren(...[el('h3', {}, a.title), a.text ? el('pre', { tabindex: 0 }, a.text) : null, groups.map(g => g.view),
    a.whole ? null : el('p', { class: 'small' }, 'Показано не целиком, поэтому разрешить отсюда нельзя. Ответьте в терминале на той машине.'),
    el('div', { class: 'acts' }, a.whole ? el('button', { class: 'act solid', type: 'button', onclick: go }, yes) : null,
      a.whole && a.edits ? el('button', { class: 'act', type: 'button', onclick: () => decide(true, { edits: true }, 'Агент правит файлы без вопросов') }, 'Разрешить все правки') : null,
      el('button', { class: 'act', type: 'button', onclick: () => decide(false, {}, 'Отказ отправлен агенту') }, a.tool === 'ExitPlanMode' ? 'Вернуть с замечанием' : 'Отказать'))].flat().filter(Boolean));
}
function recentRows(list) {
  return table(['Агент', 'Проект', 'Состояние', 'Когда', 'Разговор'], list.map(j => el('tr', {}, el('td', { class: 'wide' }, el('b', {}, j.name || 'Без названия'), onMachine(j)), el('td', {}, el('a', { href: link(j.project) }, j.project)),
    el('td', {}, j.state === 'failed' ? status('error', JOB.failed) : j.state === 'stopped' ? status('off', 'Остановлен') : status('ok', JOB.done)), el('td', { class: 'keep' }, when(j.at)), el('td', {}, talkButton({ ...j, talk: true })))));
}

// ---- общие кирпичи
const table = (heads, rows) => el('div', { class: 'card table' }, el('table', {}, el('thead', {}, el('tr', {}, heads.map(h => el('th', { class: h[0] === '>' ? 'n' : null, scope: 'col' }, h.replace('>', ''))))), el('tbody', {}, rows)));
const head = (title, ...right) => el('div', { class: 'head' }, el('h2', {}, title), right);
const tags = (list, make = p => el('a', { href: link(p) }, p)) => list.length ? el('div', { class: 'tags' }, list.map(make)) : null;
const chips = (key, items) => el('div', { class: 'chips', role: 'group' }, items.map(([value, text, count]) =>
  el('button', { class: 'chip', type: 'button', 'aria-pressed': String(pick[key] === value), onclick: () => { pick[key] = value; draw(); } }, text, count != null ? el('small', {}, String(count)) : null)));
const more = (id, n, few) => n > few ? el('button', { class: 'more', type: 'button', onclick: () => { opened.has(id) ? opened.delete(id) : opened.add(id); draw(); } }, opened.has(id) ? 'Свернуть' : `Показать все: ${n}`) : null;

function progress(t) {
  if (!t.total) return el('span', { class: 'soft small' }, 'Список задач не ведётся');
  const bar = svg('svg', { class: 'bar', viewBox: '0 0 100 6', preserveAspectRatio: 'none', 'aria-hidden': 'true' }, svg('rect', { class: 'bg', width: 100, height: 6 }), svg('rect', { class: 'act', width: (t.done + t.active) / t.total * 100, height: 6 }), svg('rect', { class: 'done', width: t.done / t.total * 100, height: 6 }));
  return el('div', { class: 'prog' }, el('div', { class: 'row' }, el('span', { class: 'n' }, `${t.done} из ${t.total}`), el('span', { class: 'soft' }, [t.active && `в работе ${t.active}`, t.you && `нужны вы: ${t.you}`].filter(Boolean).join(', '))), bar);
}

// ---- что требует внимания
function problemsOf(project) {
  const mine = x => !project || x.project === project;
  return [
    ...(data.alerts || []).filter(mine),
    ...data.sessions.filter(s => s.status === 'waiting' && !s.agent && mine(s)).map(s => ({ ...s, own: true, note: 'Ждёт вашего ответа или разрешения' })),
    ...data.agents.filter(a => (a.status === 'waiting' || a.broken) && mine(a)).map(a => ({ ...a, open: a.runs[0] && a.runs[0].open })),
    ...data.automations.filter(a => a.broken && mine(a)),
  ];
}
function attention(project) {
  const items = problemsOf(project);
  if (!items.length) return null;
  return el('div', { class: 'attention' }, items.map(a => (a.own ? node => clicks(node, goes(a)[1]) : node => node)(el('div', { class: 'alert ' + (a.status === 'waiting' ? 'warn' : 'bad') }, status(a.status, a.remote && a.status === 'late' && 'Молчит'),
    el('div', {}, el('p', {}, el('b', {}, a.name), ' ', el('span', { class: 'soft' }, a.project), onMachine(a)), a.hint ? el('p', {}, a.hint) : null, a.note ? el('p', { class: 'small soft' }, a.note) : null),
    a.own ? goButton(a) : a.open ? el('a', { class: 'act solid', href: a.open }, 'Открыть в Claude') : a.task ? taskButtons(a) : !project && a.project ? el('a', { class: 'act', href: link(a.project) }, 'К проекту') : el('span')))));
}
function headline() {
  const items = problemsOf(), w = items.filter(a => a.status === 'waiting').length, l = items.filter(a => a.status === 'limit').length, b = items.length - w - l, out = [];
  if (w) out.push(`${w} ${plural(w, 'ждёт', 'ждут', 'ждут')} вашего ответа`);
  if (b) out.push(`${b} ${plural(b, 'сбой', 'сбоя', 'сбоев')}`);
  if (l) out.push(`${l} ${plural(l, 'тревога', 'тревоги', 'тревог')} по расходу`);
  return out.length ? out.join(', ') : 'Всё спокойно';
}
// на какой машине это происходит; у своего компьютера подписи нет
const onMachine = x => x.machine ? el('span', { class: 'small soft' }, ' · ' + x.machine) : null;
const running = () => ({ sessions: data.sessions.filter(s => s.status === 'running'), subs: data.subagents.filter(s => s.status === 'running') });

// ---- мостик
function stats() {
  const d = data, now = running(), you = d.projects.reduce((s, p) => s + total(p).you, 0), week = d.projects.reduce((s, p) => s + p.usd_agents + p.usd_other, 0);
  const stat = (href, value, text, extra, cls) => el('a', { class: 'card stat ' + (cls || ''), href }, el('b', {}, value), el('span', {}, text), extra);
  const days = d.daily || [], max = Math.max(1e-9, ...days.map(x => x[1]));
  let spark = null;
  if (days.length) {
    spark = svg('svg', { class: 'spark', viewBox: `0 0 ${days.length * 10} 26`, preserveAspectRatio: 'none', role: 'img', 'aria-label': 'Расход по дням за 14 дней' });
    days.forEach(([day, v], i) => {
      const h = v ? Math.max(2, v / max * 26) : 1, r = svg('rect', { class: i === days.length - 1 ? 'now' : '', x: i * 10 + 1, y: 26 - h, width: 7, height: h, rx: 1 });
      r.addEventListener('mousemove', e => tip(e, `${new Date(day).toLocaleDateString('ru-RU', { day: 'numeric', month: 'long' })}\n≈ ${usd(v)}`));
      r.addEventListener('mouseleave', () => tip());
      spark.append(r);
    });
  }
  return el('div', { class: 'stats' },
    stat('#/work', String(now.sessions.length), plural(now.sessions.length, 'сессия работает', 'сессии работают', 'сессий работают'), el('span', {}, `открыто всего: ${d.sessions.length}`)),
    stat('#/work', String(now.subs.length), plural(now.subs.length, 'субагент в деле', 'субагента в деле', 'субагентов в деле'), el('span', {}, `за двое суток: ${d.subagents.length}`)),
    stat('#/tasks', String(you), plural(you, 'задача ждёт вас', 'задачи ждут вас', 'задач ждут вас'), el('span', {}, 'открыть доску задач'), you ? 'warn' : ''),
    stat('#/', '≈ ' + Math.round(week) + ' $', 'за 7 дней по ценам API', spark));
}
function crew(list) {
  if (!list.length) return el('p', { class: 'card empty' }, 'Открытых сессий Claude нет. Откройте сессию в приложении, и она появится здесь.');
  return el('ul', { class: 'card crew' }, list.map(s => {
    const subs = data.subagents.filter(x => x.session === s.session && x.status === 'running');
    return clicks(el('li', {}, el('div', { class: 'who' }, el('span', { class: 'dot ' + (s.status === 'idle' ? '' : s.status), role: 'img', 'aria-label': STATUS[s.status][0] }), el('b', {}, s.name), el('a', { class: 'small', href: link(s.project) }, s.project), onMachine(s),
      el('span', { class: 'end small soft' }, s.status === 'waiting' ? 'ждёт вас' : s.status === 'idle' ? (JOB[s.job] || 'свободна').toLowerCase() : 'работает', goButton(s, true))),
      subs.length ? el('ul', { class: 'kids' }, subs.map(x => el('li', {}, el('span', { class: 'type' }, x.type || 'субагент'), el('span', {}, x.task || 'без описания'), el('span', { class: 'n' }, since(x.started))))) : null), goes(s)[1]);
  }));
}
function queue() {
  const rows = [...data.automations.filter(a => a.next && !a.paused), ...data.agents.filter(a => a.next)].sort((a, b) => new Date(a.next) - new Date(b.next)).slice(0, 7);
  if (!rows.length) return el('p', { class: 'card empty' }, 'Ближайших запусков нет.');
  return el('ul', { class: 'card queue' }, rows.map(a => el('li', {}, el('time', { datetime: a.next, title: when(a.next) }, until(a.next)), el('div', {}, el('span', {}, a.name), el('span', { class: 'small soft' }, `${a.project} · ${when(a.next)}`)))));
}
function projectState(p) {
  if (p.waiting || p.waiting_sessions) return status('waiting');
  if (p.broken) return status('error', 'Есть сбой');
  if (p.sessions) return status('running');
  return el('span', { class: 'soft small' }, p.active_at ? 'Тихо' : 'Сессий не было');
}
function projectCard(p) {
  const t = total(p), g = p.git;
  return el('article', { class: 'card tile click', 'data-find': [p.name, p.does || '', ...(p.stack || [])].join(' ').toLowerCase() },
    el('div', { class: 'row' }, el('h3', {}, el('a', { href: link(p.name) }, p.name)), projectState(p)),
    el('p', { class: 'soft' }, p.does || 'Без описания: добавьте его в catalog.json'),
    t.total ? progress(t) : null,
    tags((p.stack || []).slice(0, 4), x => el('span', {}, x)),
    el('div', { class: 'foot' }, el('span', {}, p.active_at ? 'Сессия ' + when(p.active_at) : 'Сессий не было'), el('span', {}, !g ? 'без git' : g.dirty ? `не сохранено: ${g.dirty}` : 'всё в git')));
}
const PROJECTS = { all: ['Все', () => true], live: ['Идёт работа', p => p.sessions], you: ['Ждут вас', p => p.waiting || p.waiting_sessions || p.broken || total(p).you], tasks: ['С задачами', p => total(p).total] };
function projectsBlock() {
  const all = data.projects.filter(p => p.folder), list = all.filter(PROJECTS[pick.projects][1]);
  const id = 'allprojects', show = opened.has(id) || pick.projects !== 'all' || find ? list : list.slice(0, 9);
  return el('section', {}, head('Проекты', chips('projects', Object.entries(PROJECTS).map(([k, [text, f]]) => [k, text, all.filter(f).length]))),
    list.length ? el('div', { class: 'grid' }, show.map(projectCard)) : el('p', { class: 'card empty' }, 'Сейчас таких проектов нет.'),
    pick.projects === 'all' ? more(id, list.length, 9) : null);
}
function agentCard(a) {
  return el('article', { class: 'card tile' },
    el('div', { class: 'row' }, el('h3', {}, a.name), status(a.status)),
    el('p', { class: 'small soft' }, el('a', { href: link(a.project) }, a.project), ' · ', a.next ? 'следующий ' + when(a.next) : schedule(a.schedule)),
    strip(a),
    agentButtons(a),
    el('div', { class: 'foot' }, el('span', {}, (a.runs.find(r => r.models.length) || { models: ['—'] }).models[0]), el('span', {}, a.all30 ? `успешно ${a.ok30} из ${a.all30}` : 'запусков нет'), el('span', {}, '≈ ' + usd(a.week_usd) + ' за 7 дней')));
}
function machinesBlock() {
  const list = data.machines || [];
  if (!list.length) return null;
  return el('section', {}, head('Машины'), table(['Машина', 'Связь', '>Открыто сессий', '>Расход за 7 дней', 'Claude'], list.map(m => el('tr', {},
    el('td', { class: 'wide' }, el('b', {}, m.name), Math.abs(m.skew) > 300 ? el('span', { class: 'small soft' }, 'Часы расходятся с этим компьютером, время запусков может быть неверным') : null),
    el('td', {}, m.online ? status('ok', 'На связи') : [status('lost'), el('span', { class: 'small soft note' }, 'последний раз ' + when(m.seen))]),
    el('td', { class: 'n' }, m.online ? String(m.sessions) : '—'), el('td', { class: 'n' }, '≈ ' + usd(m.usd_week)), el('td', { class: 'keep' }, m.version || '—')))));
}
function spend(list) {
  const rows = list.filter(p => p.usd_agents + p.usd_other > 0).sort((a, b) => b.usd_agents + b.usd_other - a.usd_agents - a.usd_other), max = Math.max(...rows.map(p => p.usd_agents + p.usd_other));
  if (!rows.length) return el('p', { class: 'card empty' }, 'За неделю расхода нет.');
  const square = c => svg('svg', { viewBox: '0 0 12 12', 'aria-hidden': 'true' }, svg('rect', { class: c, width: 12, height: 12, rx: 3 }));
  const id = 'spend', show = opened.has(id) ? rows : rows.slice(0, 8);
  return el('div', {}, el('div', { class: 'card spend' }, show.map(p => {
    const a = p.usd_agents / max * 1000, o = p.usd_other / max * 1000, gap = a && o ? 4 : 0;
    const bar = svg('svg', { viewBox: '0 0 1000 10', preserveAspectRatio: 'none', 'aria-hidden': 'true' });
    if (a) bar.append(svg('rect', { class: 'a', width: Math.max(a, 3), height: 10 }));
    if (o) bar.append(svg('rect', { class: 'o', x: a ? Math.max(a, 3) + gap : 0, width: Math.max(o - gap, 2), height: 10 }));
    const text = `${p.name}\nАгенты: ${usd(p.usd_agents)}\nВаши сессии: ${usd(p.usd_other)}`;
    bar.addEventListener('mousemove', e => tip(e, text)); bar.addEventListener('mouseleave', () => tip());
    return [el('a', { href: link(p.name) }, p.name), bar, el('span', { class: 'n' }, '≈ ' + usd(p.usd_agents + p.usd_other))];
  })), more(id, rows.length, 8), el('p', { class: 'key small soft' }, el('span', {}, square('a'), 'Агенты'), el('span', {}, square('o'), 'Ваши сессии с Claude')));
}
function home() {
  const d = data, now = running();
  const board = [...d.sessions].sort((a, b) => ['waiting', 'running', 'idle'].indexOf(a.status) - ['waiting', 'running', 'idle'].indexOf(b.status));
  return [
    titled([el('h1', {}, headline()), el('p', { class: 'quiet' }, now.sessions.length ? `Сейчас на борту: сессий ${now.sessions.length}, субагентов ${now.subs.length}.` : 'Сессии Claude сейчас не работают.')]),
    attention(), stats(), machinesBlock(),
    el('div', { class: 'split' }, el('section', {}, head('Сейчас на борту'), crew(board)), el('section', {}, head('Дальше по расписанию'), queue())),
    projectsBlock(),
    el('section', {}, head('Агенты'), el('div', { class: 'grid' }, d.agents.map(agentCard))),
    el('section', {}, head('Расход за 7 дней'), spend(d.projects),
      el('p', { class: 'small soft' }, `Это оценка по ценам API на ${new Date(d.prices_checked).toLocaleDateString('ru-RU')}, а не списание: подписка тратит общий лимит.`)),
  ];
}

// ---- доска задач
function tasksPage() {
  const items = data.projects.flatMap(p => (p.tasks || []).flatMap(t => t.rest.map(([state, text]) => ({ state, text, project: p.name, label: t.label }))));
  const hidden = data.projects.reduce((s, p) => s + (p.tasks || []).reduce((n, t) => n + t.total - t.done - t.rest.length, 0), 0);
  const column = (state, title, empty) => {
    const list = items.filter(x => x.state === state), id = 'col/' + state, show = opened.has(id) || find ? list : list.slice(0, 20);
    return el('section', { class: 'col' }, el('h2', {}, status(state, title), el('span', { class: 'count' }, String(list.length))),
      list.length ? show.map(x => el('article', { class: 'card ticket', 'data-find': `${x.project} ${x.text}`.toLowerCase() }, el('p', {}, x.text), tags([x.project + (x.label ? ' ' + x.label : '')], n => el('a', { href: link(x.project) }, n)))) : el('p', { class: 'empty' }, empty),
      find ? null : more(id, list.length, 20));
  };
  const done = data.projects.reduce((s, p) => s + total(p).done, 0);
  return [el('h1', {}, 'Задачи'), el('p', { class: 'quiet' }, `Из файлов проектов. Сделано ${done}, осталось ${items.length + hidden}.`),
    el('div', { class: 'tools' }, search('Найти задачу или проект')), none(),
    el('div', { class: 'board' }, column('you', 'Нужны вы', 'Решений от вас не ждут.'), column('active', 'В работе', 'Сейчас ничего не взято в работу.'), column('open', 'Не начато', 'Очередь пуста.')),
    hidden > 0 ? el('p', { class: 'small soft' }, `Ещё ${hidden} не показаны: из каждого списка берутся первые 40.`) : null];
}

// ---- процессы
function sessionRows(list, showProject) {
  if (!list.length) return el('p', { class: 'card empty' }, 'Открытых сессий нет.');
  return table(['Сессия', ...(showProject ? ['Проект'] : []), 'Состояние', 'Субагенты сейчас', 'Открыта с', 'Управление'], list.map(s => {
    const subs = data.subagents.filter(x => x.session === s.session && x.status === 'running');
    return clicks(el('tr', {}, el('td', { class: 'wide' }, el('b', {}, s.name), onMachine(s), s.role ? el('span', { class: 'small soft' }, 'Роль: ' + s.role) : null), showProject ? el('td', {}, el('a', { href: link(s.project) }, s.project)) : null,
      el('td', {}, sessionState(s), s.detail ? el('span', { class: 'small soft note' }, s.detail) : null), el('td', { class: 'wide' }, subs.length ? subs.map(x => el('span', { class: 'small' }, `${x.type || 'субагент'}: ${x.task || 'без описания'}`)) : '—'), el('td', { class: 'keep' }, when(s.started)),
      el('td', {}, sessionButtons(s))), goes(s)[1]);
  }));
}
function subRows(list, showProject) {
  if (!list.length) return el('p', { class: 'card empty' }, 'За двое суток субагентов не было.');
  const id = 'subs', show = opened.has(id) ? list : list.slice(0, 15);
  return el('div', {}, table(['Субагент', ...(showProject ? ['Проект'] : []), 'Состояние', 'Модель', 'Начал', '>Работал'], show.map(x => el('tr', {},
    el('td', { class: 'wide' }, el('b', {}, x.task || 'Без описания'), onMachine(x), el('span', { class: 'small soft' }, x.type)), showProject ? el('td', {}, el('a', { href: link(x.project) }, x.project)) : null,
    el('td', {}, status(x.status, { ok: 'Закончил', error: 'Прерван' }[x.status])), el('td', { class: 'keep' }, x.model || '—'), el('td', { class: 'keep' }, when(x.started)), el('td', { class: 'n' }, lasted(x.seconds))))), more(id, list.length, 15));
}
const autoRows = (list, showProject) => table(['Задача', ...(showProject ? ['Проект'] : []), 'Состояние', 'Последний запуск', 'Следующий', 'Управление'], list.map(a => el('tr', {},
  el('td', {}, el('b', {}, a.name), onMachine(a), el('span', { class: 'small soft' }, a.does)), showProject ? el('td', {}, el('a', { href: link(a.project) }, a.project)) : null,
  el('td', {}, status(a.status, a.remote ? a.status === 'late' && 'Молчит' : a.status === 'running' && !a.next && 'Работает'), a.note ? el('span', { class: 'small note' }, a.note) : null, a.hint ? el('span', { class: 'small soft note' }, a.hint) : null, a.failed && !a.broken ? el('span', { class: 'small soft' }, 'Последний сбой: ' + when(a.failed)) : null),
  el('td', { class: 'keep' }, when(a.last)), el('td', { class: 'keep' }, a.next ? when(a.next) : a.always && a.status === 'running' ? 'работает постоянно' : '—'),
  el('td', {}, a.remote ? el('span', { class: 'small soft' }, 'На чужом сервере, только просмотр') : a.machine ? el('span', { class: 'small soft' }, 'Только просмотр') : taskButtons(a)))));
function processGroups() {
  const groups = new Map();
  for (const p of procs || []) {
    const copy = /[\\/]\.claude[\\/]worktrees[\\/][^\\/]+/i.test(p.script), path = p.script.replace(/[\\/]\.claude[\\/]worktrees[\\/][^\\/]+/i, '');
    const key = (p.machine || '') + '|' + path, g = groups.get(key) || { path, machine: p.machine, project: p.project, list: [], copy };
    g.list.push(p); groups.set(key, g);
  }
  return [...groups.values()];
}
function processRows() {
  if (procsError) return el('p', { class: 'card empty' }, 'Список не прочитан: ' + procsError);
  if (!procs) return el('p', { class: 'card empty' }, 'Читаю список процессов…');
  if (!procs.length) return el('p', { class: 'card empty' }, 'Программ из папок проектов сейчас нет.');
  return table(['Программа', 'Проект', 'Запущена', '>Память', 'Адрес', 'Управление'], processGroups().map(g => {
    const name = g.path.split(/[\\/]/).pop(), ports = [...new Set(g.list.flatMap(p => p.ports))], n = g.list.length, keys = g.list.filter(p => !p.self && p.key).map(p => p.key);
    return el('tr', {}, el('td', { class: 'wide' }, el('b', {}, name, n > 1 ? ` × ${n}` : ''), onMachine(g), el('span', { class: 'small mono soft' }, g.path), g.copy ? el('span', { class: 'small soft' }, 'Запустил агент в своей рабочей копии') : null),
      el('td', {}, el('a', { href: link(g.project) }, g.project)), el('td', { class: 'keep' }, when(g.list[0].started)), el('td', { class: 'n' }, num(g.list.reduce((s, p) => s + p.mb, 0)) + ' МБ'),
      el('td', {}, g.machine ? (ports.length ? 'порт ' + ports.slice(0, 3).join(', ') : '—') : ports.length ? ports.slice(0, 3).map(x => el('a', { class: 'small', href: 'http://127.0.0.1:' + x, target: '_blank', rel: 'noreferrer' }, '127.0.0.1:' + x)) : '—'),
      el('td', {}, keys.length ? button(n > 1 ? 'Остановить все' : 'Остановить', 'kill', keys, `${name}: остановлено`, `Остановить ${name}${n > 1 ? `, процессов: ${n}` : ''}? Незаконченная работа оборвётся.`, 'danger') : el('span', { class: 'small soft' }, g.machine ? 'Только просмотр' : 'Это сам пульт')));
  }));
}
const ACTIONS = { run: 'Запуск', stop: 'Остановка', pause: 'Пауза', resume: 'Возобновление', kill: 'Остановка процесса', start: 'Запуск агента', end: 'Остановка сессии', open: 'Открытие программы', attach: 'Открытие терминала', reply: 'Ответ агенту', decide: 'Решение по вопросу агента' };
function workPage() {
  const d = data;
  const tabs = [
    ['sessions', 'Сессии', d.sessions.length, () => [sessionRows(d.sessions, true), d.recent.length ? [head('Закончившие агенты за неделю'), recentRows(d.recent)] : null]],
    ['schedule', 'Расписание', d.automations.length, () => [autoRows(d.automations, true),
      d.unlisted.length ? [head('Не внесены в список'), el('p', { class: 'soft' }, 'Запускаются сами, но в agents.json их нет.'), table(['Название', 'Что это'], d.unlisted.map(u => el('tr', {}, el('td', {}, el('b', {}, u.name)), el('td', {}, u.what))))] : null]],
    ['programs', 'Программы', procs ? processGroups().length : null, () => [el('p', { class: 'soft' }, 'Видны программы, запущенные по полному пути из папки проекта.'), processRows()]],
    ['subs', 'Субагенты', d.subagents.length, () => [el('p', { class: 'soft' }, 'За двое суток. Отдельного субагента остановить нельзя, только вместе с его сессией.'), subRows(d.subagents, true)]],
    ['log', 'Журнал', d.log.length, () => [d.log.length ? table(['Когда', 'Действие', 'С чем', 'Итог'], d.log.map(x => el('tr', {}, el('td', { class: 'keep' }, when(x.at)), el('td', {}, ACTIONS[x.action] || x.action), el('td', {}, x.action === 'kill' ? 'процесс ' + x.target.split(':')[0] : x.target), el('td', { class: 'note' }, x.ok ? 'Выполнено' : x.note)))) : el('p', { class: 'card empty' }, 'С пульта ещё ничего не запускали и не останавливали.')]],
  ];
  const current = tabs.find(t => t[0] === pick.work) || tabs[0];
  return [titled([el('h1', {}, 'Процессы'), el('p', { class: 'quiet' }, 'Всё, что работает или запускается само.')]),
    el('div', { class: 'tabs', role: 'tablist' }, tabs.map(([key, text, count]) => el('button', { type: 'button', role: 'tab', 'aria-selected': String(key === current[0]), onclick: () => { pick.work = key; draw(); } }, text, count != null ? el('span', { class: 'count' }, String(count)) : null))),
    el('div', { role: 'tabpanel' }, current[3]())];
}

// ---- каталог
const search = hint => el('input', { id: 'find', class: 'find', type: 'search', placeholder: hint, 'aria-label': hint, value: find });
const none = () => el('p', { id: 'none', class: 'card empty', hidden: true }, 'Ничего не нашлось. Попробуйте другое слово или снимите фильтр.');
const catalogCard = (words, ...kids) => el('article', { class: 'card tile', 'data-find': words.join(' ').toLowerCase() }, kids);
const section = (title, cards) => cards.length ? el('section', { class: 'cat' }, head(title), el('div', { class: 'grid' }, cards)) : null;
function applyFind() {
  const q = find.trim().toLowerCase();
  document.querySelectorAll('[data-find]').forEach(r => { r.hidden = !!q && !r.dataset.find.includes(q); });
  document.querySelectorAll('.cat').forEach(s => { s.hidden = !s.querySelector('[data-find]:not([hidden])'); });
  const empty = $('#none');
  if (empty) empty.hidden = !!$('[data-find]:not([hidden])');
}
function modelsPage() {
  const b = data.book, sum = b.models.reduce((s, m) => s + m.bytes, 0), max = Math.max(1, ...b.models.map(m => m.bytes));
  const kinds = b.model_kinds.filter(k => b.models.some(m => m.kind === k));
  const weight = m => el('div', { class: 'prog' }, el('div', { class: 'row' }, el('span', { class: 'soft' }, 'На диске'), el('span', { class: 'n' }, size(m.bytes))),
    svg('svg', { class: 'bar', viewBox: '0 0 100 6', preserveAspectRatio: 'none', 'aria-hidden': 'true' }, svg('rect', { class: 'bg', width: 100, height: 6 }), svg('rect', { class: 'done', width: m.bytes / max * 100, height: 6 })));
  const claude = b.claude.map(m => catalogCard([m.name, m.does, ...m.projects], el('div', { class: 'row' }, el('h3', {}, m.name), el('span', { class: 'n soft' }, '≈ ' + usd(m.usd))), el('p', { class: 'soft' }, m.does), tags(m.projects)));
  const local = m => catalogCard([m.name, m.does, m.kind, ...m.projects], el('div', { class: 'row' }, el('h3', { title: m.path }, m.name), status(m.state)), el('p', { class: 'soft' }, m.does), tags(m.projects), weight(m));
  return [el('h1', {}, 'Модели'), el('p', { class: 'quiet' }, `Локальных ${b.models.length}, вместе ${size(sum)}. Свободно: ${Object.entries(b.disks).map(([d, x]) => d + ' ' + size(x)).join(', ')}.`),
    el('div', { class: 'tools' }, search('Найти модель или проект'), chips('models', [['all', 'Все'], ['claude', 'Claude', b.claude.length], ...kinds.map(k => [k, k, b.models.filter(m => m.kind === k).length])])), none(),
    ['all', 'claude'].includes(pick.models) ? section('Модели Claude за 30 дней', claude) : null,
    kinds.filter(k => ['all', k].includes(pick.models)).map(k => section(k, b.models.filter(m => m.kind === k).map(local)))];
}
function skillsPage() {
  const b = data.book, used = b.skills.filter(s => s.uses).length, order = (x, y) => y.uses - x.uses || x.name.localeCompare(y.name);
  const groups = b.skill_groups.filter(g => b.skills.some(s => s.group === g));
  const card = s => catalogCard([s.name, s.does, s.group, ...s.projects, ...s.used],
    el('div', { class: 'row' }, el('h3', {}, s.name), s.uses ? el('span', { class: 'count', title: 'Вызовов' }, String(s.uses)) : null),
    el('p', { class: 'soft' }, s.does),
    el('p', { class: 'small soft' }, s.everywhere ? 'Доступен во всех проектах' : s.projects.length ? 'Установлен в:' : 'Не установлен'), s.everywhere ? null : tags(s.projects),
    el('div', { class: 'foot' }, el('span', {}, s.used.length ? 'Применялся: ' + s.used.slice(0, 3).join(', ') : s.uses ? 'Применялся вне проектов' : 'Ещё не применялся'), s.last ? el('span', {}, when(s.last)) : null));
  return [el('h1', {}, 'Скиллы'), el('p', { class: 'quiet' }, `Всего ${b.skills.length}, хотя бы раз Claude применил ${used}. Вызовы считаются по журналам; скиллы, вызванные вами через «/», сюда не входят.`),
    el('div', { class: 'tools' }, search('Найти скилл, задачу или проект'), el('button', { class: 'chip', type: 'button', 'aria-pressed': String(pick.used), onclick: () => { pick.used = !pick.used; draw(); } }, 'Только применявшиеся', el('small', {}, String(used)))),
    chips('skills', [['all', 'Все'], ...groups.map(g => [g, g, b.skills.filter(s => s.group === g).length]), ['roles', 'Роли агентов', b.roles.length]]), none(),
    groups.filter(g => ['all', g].includes(pick.skills)).map(g => section(g, b.skills.filter(s => s.group === g && (!pick.used || s.uses)).sort(order).map(card))),
    ['all', 'roles'].includes(pick.skills) ? section('Роли агентов', b.roles.filter(r => !pick.used || r.launches).map(r => catalogCard([r.name, r.does, 'роль', ...r.projects],
      el('div', { class: 'row' }, el('h3', {}, r.name), r.launches ? el('span', { class: 'count', title: 'Запусков' }, String(r.launches)) : null), el('p', { class: 'soft' }, r.does), tags(r.projects)))) : null];
}
function stackPage() {
  const b = data.book;
  return [el('h1', {}, 'Стек'), el('p', { class: 'quiet' }, 'На чём построены проекты. Определяется по файлам в их папках.'), el('div', { class: 'tools' }, search('Найти технологию или проект')), none(),
    b.stack_groups.map(g => section(g, b.stack.filter(s => s.group === g).map(s => catalogCard([s.name, s.does, g, ...s.projects],
      el('div', { class: 'row' }, el('h3', {}, s.name), el('span', { class: 'count', title: 'Проектов' }, String(s.projects.length))), el('p', { class: 'soft' }, s.does), tags(s.projects)))))];
}

// ---- проект
function runTable(a) {
  const all = opened.has(a.id), list = all ? a.runs : a.runs.slice(0, 8);
  if (!list.length) return el('p', { class: 'card empty' }, 'Запусков пока не было.');
  return el('div', {}, table(['Начало', '>Длился', 'Статус', 'Модель', '>Ответ, токены', '>Прочитано, токены', '>Стоимость', 'Подробности'], list.map(r => el('tr', {},
    el('td', { class: 'keep' }, when(r.started)), el('td', { class: 'n' }, lasted(r.seconds)), el('td', {}, status(r.status)),
    el('td', { class: 'keep' }, r.models[0] || '—', r.models.length > 1 ? el('span', { class: 'small soft' }, 'и ' + r.models.slice(1).join(', ')) : null),
    el('td', { class: 'n' }, r.models.length ? num(r.tokens.output) : '—'), el('td', { class: 'n' }, r.models.length ? short(r.tokens.input + r.tokens.cache) : '—'),
    el('td', { class: 'n' }, r.models.length ? '≈ ' + usd(r.usd) : '—'),
    el('td', { class: 'note' }, r.hint, r.note ? el('span', { class: r.hint ? 'small soft' : '' }, r.note) : null, r.result ? el('span', { class: 'small mono' }, r.result) : null, r.open ? el('a', { class: 'small', href: r.open }, 'Открыть в Claude') : null)))), more(a.id, a.runs.length, 8));
}
const facts = list => el('dl', { class: 'card facts' }, list.filter(x => x[1] != null && x[1] !== '').map(([k, v]) => el('div', {}, el('dt', {}, k), el('dd', {}, String(v)))));
function project(name) {
  const p = data.projects.find(x => x.name === name), agents = data.agents.filter(a => a.project === name), autos = data.automations.filter(a => a.project === name);
  if (!p) return [el('h1', {}, name), el('p', { class: 'quiet' }, 'Такого проекта пульт не знает.')];
  const mine = data.sessions.filter(s => s.project === name), subs = data.subagents.filter(s => s.project === name), b = data.book;
  const skills = b.skills.filter(s => s.projects.includes(name) || s.used.includes(name)), models = b.models.filter(m => m.projects.includes(name));
  const plain = list => el('div', { class: 'card tile' }, tags(list, x => el('span', {}, x)));
  return [
    titled([el('h1', {}, name), el('p', { class: 'quiet' }, p.does || '')], name),
    attention(name),
    facts([['Папка', p.folder], ['Ветка git', p.git && p.git.branch], ['Последний коммит', p.git && p.git.at && `${when(p.git.at)}: ${p.git.text}`], ['Не сохранено файлов', p.git && p.git.dirty], ['Расход за 7 дней', '≈ ' + usd(p.usd_agents + p.usd_other)]]),
    p.pult ? el('p', { class: 'soft' }, 'Этапами и тикетами этого проекта управляет пульт AI-SDLC: откройте Пульт.cmd в папке AI-SDLC-AB\\V1\\pult.') : null,
    (p.tasks || []).map((t, i) => { const id = `tasks/${name}/${i}`; return el('section', {}, head('Задачи' + (t.label ? ' ' + t.label : ''), el('span', { class: 'small soft mono' }, t.source)),
      el('div', { class: 'card tile' }, progress(t)),
      t.rest.length ? [table(['Осталось', 'Состояние'], (opened.has(id) ? t.rest : t.rest.slice(0, 8)).map(([k, x]) => el('tr', {}, el('td', { class: 'wide' }, x), el('td', { class: 'keep' }, status(k))))), more(id, t.rest.length, 8),
        t.total - t.done > t.rest.length ? el('p', { class: 'small soft' }, `Показаны первые ${t.rest.length} из ${t.total - t.done}, остальные в файле.`) : null] : null); }),
    mine.length ? el('section', {}, head('Открытые сессии'), crew(mine), sessionRows(mine)) : null,
    agents.map(a => el('section', {}, head(a.name, status(a.status)), el('p', { class: 'quiet' }, a.does), agentButtons(a),
      facts([['Роль', a.role], ['Расписание', schedule(a.schedule)], ['Следующий запуск', a.next && when(a.next)], ['Всего запусков', a.total_runs], ['Расход за 7 дней', '≈ ' + usd(a.week_usd)], ['Недельный лимит', a.weekly_limit_usd ? usd(a.weekly_limit_usd) : 'не задан']]),
      el('p', {}), runTable(a))),
    autos.length ? el('section', {}, head('Автоматизация'), autoRows(autos)) : null,
    subs.length ? el('section', {}, head('Субагенты за двое суток'), subRows(subs)) : null,
    p.stack && p.stack.length ? el('section', {}, head('Стек'), plain(p.stack)) : null,
    skills.length ? el('section', {}, head('Скиллы'), plain(skills.map(s => s.name))) : null,
    models.length ? el('section', {}, head('Локальные модели'), plain(models.map(m => m.name))) : null,
    p.models.length ? el('section', {}, head('Модели Claude за 7 дней'), table(['Модель', '>Стоимость'], p.models.map(([m, c]) => el('tr', {}, el('td', {}, m), el('td', { class: 'n' }, '≈ ' + usd(c))))), el('p', { class: 'small soft' }, 'Вместе с вашими сессиями в этом проекте.')) : null,
  ];
}

// ---- каркас
const PAGES = { '#/': ['Мостик', home, 'home'], '#/tasks': ['Задачи', tasksPage, 'tasks'], '#/work': ['Процессы', workPage, 'work'], '#/models': ['Модели', modelsPage, 'models'], '#/skills': ['Скиллы', skillsPage, 'skills'], '#/stack': ['Стек', stackPage, 'stack'] };
// спидометр лимита: шкала 240°, зоны зелёная, жёлтая и красная; красная начинается с порога тревоги
function gauge(label, title, used, reset, mark) {
  const known = used != null, v = known ? Math.min(100, Math.max(0, used)) : 0, red = mark || 100, amber = red * .75;
  const level = !known ? 'none' : v >= red ? 'bad' : v >= amber ? 'warn' : 'ok';
  const at = (p, r) => { const a = (150 + p * 2.4) * Math.PI / 180; return [(60 + r * Math.cos(a)).toFixed(2), (56 + r * Math.sin(a)).toFixed(2)]; };
  const zone = (from, to, cls) => from < to ? svg('path', { class: 'zone ' + cls, d: `M${at(from, 47)}A47 47 0 ${(to - from) * 2.4 > 180 ? 1 : 0} 1 ${at(to, 47)}` }) : '';
  const tick = p => { const [x1, y1] = at(p, p % 50 ? 38 : 35), [x2, y2] = at(p, 41); return svg('line', { class: 'tick', x1, y1, x2, y2 }); };
  const value = svg('text', { class: 'value', x: 60, y: 88, 'text-anchor': 'middle' });
  value.textContent = known ? used + '%' : '—';
  const text = `${title}: ${known ? `потрачено ${used}%` : 'окно сменилось после замера, жду новый'}` + (known && reset ? `\nСброс через ${lasted((new Date(reset) - Date.now()) / 1000)}: ${when(reset)}` : '') + `\nЗамер: ${when(data.limits.at)}`;
  const dial = svg('svg', { viewBox: '0 0 120 92', 'aria-hidden': 'true' },
    zone(0, amber, 'ok'), zone(amber, red, 'warn'), zone(red, 100, 'bad'), ...Array.from({ length: 11 }, (_, i) => tick(i * 10)),
    known ? svg('polygon', { class: 'needle', points: '60,52.5 22,56 60,59.5', transform: `rotate(${-30 + v * 2.4} 60 56)` }) : '',
    svg('circle', { class: 'hub', cx: 60, cy: 56, r: 7 }), svg('circle', { class: 'pin', cx: 60, cy: 56, r: 2.5 }), value);
  const box = el('div', { class: 'gauge ' + level, role: 'img', 'aria-label': text }, dial, el('span', {}, label));
  box.addEventListener('mousemove', e => tip(e, text)); box.addEventListener('mouseleave', () => tip());
  return box;
}
// лимиты в верхней строке: видны на всех разделах
function limitsBar() {
  const l = data.limits, marks = data.limit_marks || {};
  if (!l) return [];
  const age = Date.now() - new Date(l.at), passed = r => r && new Date(r) < Date.now();
  // замер старше самого окна или сделанный до сброса ничего не говорит о текущем расходе
  const one = (label, title, used, reset, span, mark) => passed(reset) || age > span ? gauge(label, title, null, null, mark) : gauge(label, title, used, reset, mark);
  const soon = l.five_hour_reset && !passed(l.five_hour_reset);
  return [one(soon ? '5 часов до ' + time(new Date(l.five_hour_reset)) : '5 часов', 'За 5 часов', l.five_hour, l.five_hour_reset, DAY * 5 / 24, marks.limit_five_hour),
    one('неделя', 'За неделю, все модели', l.week, l.week_reset, DAY * 7, marks.limit_week),
    ...(l.models || []).map(m => one(m.name, 'За неделю, ' + m.name, m.used, m.reset, DAY * 7, marks.limit_week)),
    age > DAY / 12 ? el('span', { class: 'small old' }, 'замер устарел') : null].filter(Boolean);
}
function side(current) {
  const at = location.hash || '#/', you = data.projects.reduce((s, p) => s + total(p).you, 0), now = running(), bad = problemsOf().length;
  const badge = { '#/': bad ? el('b', { class: 'count bad' }, String(bad)) : null, '#/tasks': you ? el('b', { class: 'count warn' }, String(you)) : null, '#/work': now.sessions.length ? el('b', { class: 'count' }, String(now.sessions.length)) : null };
  const item = p => {
    const state = p.waiting || p.waiting_sessions ? ['waiting', 'ждёт вас'] : p.broken ? ['error', 'есть сбой'] : p.sessions ? ['running', 'идёт работа'] : ['', 'тихо'];
    return el('a', { class: 'nav', href: link(p.name), 'aria-current': p.name === current ? 'page' : null }, el('i', { class: 'dot ' + state[0], role: 'img', 'aria-label': state[1] }), el('span', {}, p.name));
  };
  const all = data.projects.filter(p => p.folder), id = 'sidebar';
  // сверху те, где что-то происходит, дальше по свежести; выбранный проект виден всегда
  const rank = p => p.waiting || p.waiting_sessions || p.broken ? 0 : p.sessions ? 1 : 2;
  const sorted = [...all].sort((a, b) => rank(a) - rank(b));
  const show = opened.has(id) ? sorted : sorted.filter((p, i) => i < 10 || p.name === current);
  const scroll = $('#side').scrollTop;
  $('#side').replaceChildren(el('a', { class: 'brand', href: '#/' }, icon('models'), 'ConnDeck'),
    ...Object.entries(PAGES).map(([h, [text, , pic]]) => el('a', { class: 'nav', href: h, 'aria-current': h === at ? 'page' : null }, icon(pic), el('span', {}, text), badge[h] || null)),
    el('h2', {}, 'Проекты'), ...show.map(item), ...[more(id, all.length, 10)].filter(Boolean));
  $('#side').scrollTop = scroll;
}
function topbar() {
  $('#limits').replaceChildren(...limitsBar());
  $('#live').replaceChildren(el('i', { class: 'dot ' + (data.problems.length ? 'error' : 'running'), 'aria-hidden': 'true' }), el('span', {}, 'данные ' + when(data.collected)));
}
function draw() {
  if (!data) return;
  if (!data.book) return $('#main').replaceChildren(el('h1', {}, 'Пульт обновился'), el('p', {}, 'Работает ещё старая версия сервера. Перезапустите ConnDeck, и новая страница откроется сама.'));
  const m = /^#\/p\/(.+)$/.exec(location.hash), name = m && decodeURIComponent(m[1]), page = PAGES[location.hash] || PAGES['#/'], old = $('#find'), focus = old && document.activeElement === old && [old.selectionStart, old.selectionEnd];
  document.title = (name || (page === PAGES['#/'] ? headline() : page[0])) + ' · ConnDeck';
  tip(); side(name); topbar();
  const body = name ? project(name) : page[1]();
  $('#main').replaceChildren(...[body, data.ready ? null : el('p', { class: 'quiet' }, 'Папки проектов ещё читаются, это займёт до минуты.'),
    data.problems.length ? el('div', { class: 'warnbox' }, el('b', {}, 'Часть данных не прочитана'), data.problems.map(p => el('p', { class: 'note' }, p))) : null,
    el('p', { class: 'small soft stamp' }, 'Данные собраны: ' + when(data.collected))].flat(9).filter(Boolean));
  const f = $('#find');
  if (f) {
    f.addEventListener('input', () => { const was = !!find; find = f.value; was !== !!find && location.hash === '#/tasks' ? draw() : applyFind(); });
    applyFind();
    if (focus) { f.focus(); f.setSelectionRange(...focus); }
  }
}

// ---- палитра команд (Ctrl+K): переход куда угодно и действия с задачами
let found = [], chosen = 0;
function commands() {
  const go = hash => () => { location.hash = hash; };
  const toList = (hash, key, value, word) => () => { pick[key] = value; location.hash = hash; setTimeout(() => { find = word; const f = $('#find'); if (f) f.value = word; applyFind(); }, 0); };
  return [
    ...Object.entries(PAGES).map(([h, [text, , pic]]) => ({ text, kind: 'Раздел', pic, run: go(h) })),
    ...data.projects.filter(p => p.folder).map(p => ({ text: p.name, kind: 'Проект', words: p.does, pic: 'home', run: go(link(p.name)) })),
    ...data.automations.flatMap(a => taskActions(a).map(x => ({ text: `${x[0]}: ${a.name}`, kind: 'Команда', words: a.does + ' ' + a.project, pic: 'work', run: () => act(x[1], x[2], x[3], x[4], x[0], x[5]) }))),
    ...data.sessions.filter(s => s.open).map(s => ({ text: 'Открыть сессию: ' + s.name, kind: 'Команда', words: s.project, pic: 'work', run: () => { location.href = s.open; } })),
    ...(data.book.skills || []).map(s => ({ text: s.name, kind: 'Скилл', words: s.does, pic: 'skills', run: toList('#/skills', 'skills', 'all', s.name) })),
    ...(data.book.models || []).map(m => ({ text: m.name, kind: 'Модель', words: m.does, pic: 'models', run: toList('#/models', 'models', 'all', m.name) })),
    { text: 'Новый агент', kind: 'Команда', words: 'запустить claude задание ноутбук', pic: 'work', run: () => openLaunch() },
    { text: 'Сменить тему', kind: 'Команда', words: 'тёмная светлая', pic: 'sun', run: nextTheme },
  ];
}
function listCommands() {
  const words = $('#pq').value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const all = commands();
  found = (words.length ? all.filter(c => words.every(w => `${c.text} ${c.kind} ${c.words || ''}`.toLowerCase().includes(w))) : all.filter(c => c.kind === 'Раздел' || c.kind === 'Проект'));
  if (words.length) found.sort((a, b) => b.text.toLowerCase().includes(words[0]) - a.text.toLowerCase().includes(words[0]));
  found = found.slice(0, 40);
  chosen = 0;
  $('#plist').replaceChildren(...found.length ? found.map((c, i) => el('li', { id: 'p' + i, role: 'option', 'aria-selected': String(i === 0), onclick: () => runCommand(i), onmousemove: () => choose(i) }, icon(c.pic), el('span', {}, c.text), el('small', {}, c.kind))) : [el('li', {}, 'Ничего не нашлось')]);
  $('#pq').setAttribute('aria-activedescendant', found.length ? 'p0' : '');
}
function choose(i) {
  if (!found.length) return;
  chosen = (i + found.length) % found.length;
  document.querySelectorAll('#plist li').forEach((li, n) => li.setAttribute('aria-selected', String(n === chosen)));
  $('#p' + chosen).scrollIntoView({ block: 'nearest' });
  $('#pq').setAttribute('aria-activedescendant', 'p' + chosen);
}
function runCommand(i) {
  const c = found[i];
  if (!c) return;
  $('#palette').close();
  c.run();
}
function openPalette() {
  if (!data || !data.book || document.querySelector('dialog[open]')) return;
  $('#pq').value = '';
  $('#palette').showModal();
  listCommands();
  $('#pq').focus();
}

// ---- тема и уведомления
const THEMES = { auto: 'как в системе', light: 'светлая', dark: 'тёмная' }, dark = matchMedia('(prefers-color-scheme: dark)');
function theme() {
  const t = store.get('theme') in THEMES ? store.get('theme') : 'auto';
  document.documentElement.dataset.theme = t === 'auto' ? (dark.matches ? 'dark' : 'light') : t;
  const b = $('#theme');
  b.replaceChildren(icon({ auto: 'auto', light: 'sun', dark: 'moon' }[t]));
  b.title = `Тема: ${THEMES[t]}`; b.setAttribute('aria-label', b.title);
}
function nextTheme() {
  const keys = Object.keys(THEMES);
  store.set('theme', keys[(keys.indexOf(store.get('theme') || 'auto') + 1) % keys.length]);
  theme();
}
const notifying = () => store.get('notify') === 'on' && 'Notification' in window && Notification.permission === 'granted';
function bell() {
  const b = $('#bell');
  b.replaceChildren(icon('bell'));
  b.setAttribute('aria-pressed', String(notifying()));
  b.title = notifying() ? 'Уведомления включены, пока открыта эта вкладка' : 'Включить уведомления, когда нужно ваше участие';
  b.setAttribute('aria-label', b.title);
}
let known = null;
function notify() {
  const items = problemsOf(), keys = items.map(a => `${a.status}:${a.project}:${a.name}`);
  if (known && notifying()) {
    items.filter((a, i) => !known.has(keys[i])).slice(0, 3).forEach(a => {
      const n = new Notification(a.status === 'limit' ? a.name : a.status === 'waiting' ? 'Ждёт вас: ' + a.name : 'Сбой: ' + a.name, { body: a.project + (a.note ? '\n' + a.note : ''), tag: a.project + a.name });
      n.onclick = () => { focus(); location.hash = '#/'; if (a.own && a.talk) openTalk(a); };
    });
  }
  known = new Set(keys);
}

// ---- загрузка и события
const onProcesses = () => location.hash === '#/work';
async function loadProcesses() {
  try {
    const d = await (await fetch('/api/processes')).json();
    procsError = d.error || ''; procs = d.processes || null;
  } catch { procsError = 'нет связи с пультом'; }
  if (onProcesses()) draw();
}
let lastText = '';
async function load() {
  try {
    const r = await fetch('/api/state'), t = await r.text(), d = JSON.parse(t);
    if (d.error) throw new Error(d.error);
    if (t !== lastText) { lastText = t; data = d; if (d.book) notify(); draw(); }
  } catch (e) {
    $('#main').replaceChildren(el('h1', {}, 'Нет связи с ConnDeck'), el('p', {}, 'Запустите start.cmd в папке проекта. Страница обновится сама.'), el('p', { class: 'quiet small' }, String(e.message)));
    lastText = '';
  }
}
function menu(open) {
  document.body.classList.toggle('nav-open', open);
  $('#scrim').hidden = !open;
}
function enter() {
  const m = $('#main');
  m.classList.add('enter');
  setTimeout(() => m.classList.remove('enter'), 400);
}
addEventListener('hashchange', () => { find = ''; if ($('#find')) $('#find').value = ''; menu(false); enter(); draw(); if (onProcesses()) loadProcesses(); scrollTo(0, 0); $('#main').focus({ preventScroll: true }); });
addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && e.code === 'KeyK') { e.preventDefault(); $('#palette').open ? $('#palette').close() : openPalette(); }
  else if (e.key === '/' && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName) && !$('dialog[open]')) { e.preventDefault(); $('#find') ? $('#find').focus() : openPalette(); }
  else if (e.key === 'Escape') menu(false);
});
$('#pq').addEventListener('input', listCommands);
$('#pq').addEventListener('keydown', e => {
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); choose(chosen + (e.key === 'ArrowDown' ? 1 : -1)); }
  else if (e.key === 'Enter') { e.preventDefault(); runCommand(chosen); }
});
$('#palette').addEventListener('click', e => { if (e.target === $('#palette')) $('#palette').close(); });
$('#jump').append(icon('search'), el('span', {}, 'Поиск и команды'), el('kbd', {}, 'Ctrl K'));
$('#jump').addEventListener('click', openPalette);
$('#tform').addEventListener('submit', e => { e.preventDefault(); if (!$('#tsend').disabled) talkSend('reply', { text: $('#ttext').value }, 'Отправлено, агент продолжает'); });
$('#tclose').addEventListener('click', () => $('#talk').close());
$('#talk').addEventListener('close', () => { talk = null; $('#titems').replaceChildren(); $('#task').replaceChildren(); });
$('#tterm').addEventListener('click', () => act('attach', talk.session, 'Открываю терминал с агентом'));
$('#lform').addEventListener('submit', launchGo);
$('#lcancel').addEventListener('click', () => $('#launch').close());
$('#lplace').addEventListener('change', () => launchPlace());
$('#lmode').addEventListener('change', launchHint);
$('#menu').append(icon('menu'));
$('#menu').addEventListener('click', () => menu(!document.body.classList.contains('nav-open')));
$('#scrim').addEventListener('click', () => menu(false));
$('#theme').addEventListener('click', nextTheme);
dark.addEventListener('change', theme);
$('#bell').addEventListener('click', async () => {
  if (!('Notification' in window)) return say('Этот браузер не показывает уведомления', true);
  if (notifying()) { store.set('notify', 'off'); say('Уведомления выключены'); }
  else if (await Notification.requestPermission() === 'granted') { store.set('notify', 'on'); say('Уведомления включены. Они приходят, пока открыта эта вкладка'); }
  else say('Браузер запретил уведомления для этой страницы. Разрешите их в настройках сайта', true);
  bell();
});
theme(); bell(); enter(); load();
if (onProcesses()) loadProcesses();
// в скрытой вкладке обновляемся, только если ждём уведомлений
setInterval(() => { if (!document.hidden || notifying()) load(); }, 15000);
setInterval(() => { if (!document.hidden && onProcesses()) loadProcesses(); }, 30000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
