'use strict';

const $ = id => document.getElementById(id);
const baseTitle = {desk: '个人工作台', tasks: '我的任务', inbox: '二课收件箱'};
let state = {tasks: [], activities: [], cursor: null, last_sync: null};
let filter = 'open', selectedDate = '', pageSize = 20, editing = null, viewing = null;
let syncing = false, ready = false, readNumber = 0, syncError = '';
const dayKey = d => [d.getFullYear(), String(d.getMonth()+1).padStart(2,'0'), String(d.getDate()).padStart(2,'0')].join('-');
const today = () => dayKey(new Date());
const view = () => Object.hasOwn(baseTitle, location.hash.slice(1)) ? location.hash.slice(1) : 'desk';

function node(tag, text, css) {
  const e = document.createElement(tag);
  if (text != null) e.textContent = text;
  if (css) e.className = css;
  return e;
}
function action(text, handler, css) {
  const b = node('button', text, css);
  b.type = 'button';
  b.addEventListener('click', handler);
  return b;
}
function notice(message) {
  $('status').textContent = message;
  $('status').hidden = !message;
}
async function api(path, method = 'GET', body) {
  const res = await fetch(path, {method, cache:'no-store', headers:body ? {'Content-Type':'application/json'} : {}, body:body ? JSON.stringify(body) : undefined});
  const result = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(result.error || '请求失败，请重试。');
  return result;
}
async function load(path = '/api/state', method = 'GET', body) {
  const number = ++readNumber;
  const data = await api(path, method, body);
  // A slower write can finish after another tab action. Re-read the committed state.
  if (number !== readNumber && method !== 'GET') return load();
  if (number === readNumber) {
    state = data;
    ready = true;
    render();
  }
}
async function sync(full = false, announce = true) {
  if (syncing) return;
  syncing = true; syncError = ''; syncControls();
  try {
    await load('/api/sync', 'POST', {full});
    if (announce) notice('已同步第二课堂活动。');
    else if ($('status').textContent.startsWith('暂时无法同步二课')) notice('');
  } catch {
    syncError = '同步失败，可重试';
    notice('暂时无法同步二课。已保存的任务和活动仍可查看，稍后可点「同步活动」重试。');
    await load().catch(() => {});
  } finally {syncing = false; syncControls();}
}
function syncControls() {
  $('sync').disabled = $('full-sync').disabled = syncing;
  $('sync').textContent = syncing ? '同步中…' : '同步活动';
  const last = new Date(state.last_sync);
  const display = state.last_sync && Number.isFinite(last.getTime()) ? last.toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}) : '';
  $('sync-time').textContent = syncError || (syncing ? '正在读取二课雷达' : display ? '上次同步 ' + display : '等待首次同步');
  document.querySelector('.dot').classList.toggle('fresh', Boolean(display && !syncError));
}
function renderHeader() {
  const date = new Date(), page = view();
  $('hero-date').textContent = date.toLocaleDateString('zh-CN',{year:'numeric',month:'long',day:'numeric',weekday:'long'});
  document.querySelector('.cal-month').textContent = date.toLocaleDateString('en-US',{month:'short',year:'numeric'});
  document.querySelector('.cal-day').textContent = String(date.getDate()).padStart(2,'0');
  document.querySelector('.cal-week').textContent = date.toLocaleDateString('zh-CN',{weekday:'long'});
  $('page-title').textContent = baseTitle[page];
  document.title = baseTitle[page] + ' · 拾课';
  for (const link of document.querySelectorAll('nav a')) {
    if (link.hash === '#' + page) link.setAttribute('aria-current','page');
    else link.removeAttribute('aria-current');
  }
  const pending = state.tasks.filter(t => !t.done);
  $('summary').textContent = !ready ? '正在读取本地任务…' : page === 'inbox' ?
    '共 ' + state.activities.length + ' 条 A 类活动，可选择加入个人任务。' :
    pending.length + ' 项待办，' + pending.filter(t => t.due === today()).length + ' 项今天截止';
  $('panels').classList.toggle('single',page !== 'desk');
  $('tasks-panel').hidden = page === 'inbox';
  $('inbox-panel').hidden = page === 'tasks';
  $('all-tasks').hidden = page !== 'desk';
  $('inbox-tools').hidden = page !== 'inbox';
}
function renderWeek() {
  const week = $('week'), monday = new Date();
  monday.setDate(monday.getDate() - (monday.getDay()+6)%7);
  week.replaceChildren();
  for (let i=0; i<7; i++) {
    const d = new Date(monday); d.setDate(monday.getDate()+i);
    const key = dayKey(d), name = key === today() ? '今天' : d.toLocaleDateString('zh-CN',{weekday:'short'});
    const b = action('',() => {selectedDate = selectedDate === key ? '' : key; renderTasks();});
    b.classList.toggle('today',key === today());
    b.classList.toggle('has-task',state.tasks.some(t => !t.done && t.due === key));
    b.setAttribute('aria-pressed', String(key === selectedDate));
    b.setAttribute('aria-label', key + ' ' + name);
    b.append(node('span',name),node('b',String(d.getDate()).padStart(2,'0')));
    week.append(b);
  }
}
function empty(text, label, handler) {
  const box = node('div', null, 'empty');
  const icon = node('span','▤','glyph'); icon.setAttribute('aria-hidden','true');
  box.append(icon, node('p',text));
  if (handler) box.append(action(label,handler));
  return box;
}
function renderTasks() {
  renderWeek();
  for (const b of $('filters').children) b.setAttribute('aria-pressed',String(filter === b.dataset.filter));
  $('clear-date').hidden = !selectedDate;
  const list = $('task-list'); list.replaceChildren();
  const tasks = state.tasks.filter(t => (!selectedDate || t.due === selectedDate) &&
    (filter === 'all' || (filter === 'done' ? t.done : !t.done)))
    .sort((a,b) => Number(a.done)-Number(b.done) || (a.due || '9999').localeCompare(b.due || '9999') || b.id-a.id);
  if (!tasks.length) list.append(empty(!ready ? '正在读取任务…' : selectedDate ? '这一天没有符合条件的任务' :
    filter === 'done' ? '完成的任务会显示在这里' : '当前没有待办任务', '新建任务', () => openEditor()));
  for (const task of tasks) {
    const row = node('div',null,'task' + (task.done?' done':''));
    const toggle = action(task.done?'✓':'', async () => {
      toggle.disabled = true;
      try {await load('/api/tasks/'+task.id,'PATCH',{done:!task.done}); notice(task.done?'已恢复为待办。':'已完成任务。');}
      catch (err) {notice(err.message); toggle.disabled=false;}
    },'toggle');
    toggle.setAttribute('aria-label',(task.done?'恢复待办：':'完成：')+task.title);
    const name = action('',() => openEditor(task),'task-name');
    const meta = node('div',null,'meta');
    meta.append(node('span',task.activity_id ? '第二课堂' : '个人任务'),node('span',task.due ? task.due+' 截止' : '无截止日期'));
    name.append(node('strong',task.title),meta); row.append(toggle,name); list.append(row);
  }
}
function readableDate(raw) {
  if (!raw) return '';
  const d = new Date(raw);
  return Number.isFinite(d.getTime()) ? d.toLocaleDateString('zh-CN',{year:'numeric',month:'numeric',day:'numeric'}) : String(raw).slice(0,10);
}
function renderActivities() {
  const inInbox = view() === 'inbox', list = $('activity-list');
  list.replaceChildren(); $('next').hidden = true;
  const search = inInbox ? $('search').value.trim().toLowerCase() : '';
  const rows = state.activities.filter(a => [a.title,a.source?.name,a.location].join(' ').toLowerCase().includes(search))
    .sort((a,b) => (Date.parse(b.discovered_at) || 0)-(Date.parse(a.discovered_at) || 0) || b.id-a.id);
  $('activity-count').textContent = ready ? state.activities.length+' 条活动' : '';
  if (!rows.length) {
    list.append(empty(search?'没有找到匹配的活动':syncing?'正在同步二课活动…':state.last_sync?'当前没有 A 类活动':'同步后可挑选活动加入任务。'));
    return;
  }
  const shown = inInbox ? pageSize : 4;
  const imported = new Set(state.tasks.map(t => t.activity_id));
  for (const a of rows.slice(0,shown)) {
    const row = node('article',null,'activity'), b = action('',() => openDetail(a));
    const meta = node('div',null,'meta');
    meta.append(node('span',a.source?.name || '第二课堂'));
    if (imported.has(a.id)) meta.append(node('span','已加入'));
    meta.append(node('time',readableDate(a.published_at || a.discovered_at)));
    b.append(meta,node('h3',a.title)); row.append(b);list.append(row);
  }
  $('next').hidden = rows.length <= shown;
  $('next').textContent = inInbox?'显示更多活动':'查看全部 '+rows.length+' 条活动 ↗';
}
function renderReminders() {
  const list = $('reminders'), now = new Date();
  const matches = state.tasks.filter(t => !t.done && t.remind_at && new Date(t.remind_at) <= now);
  list.hidden = !matches.length;
  list.replaceChildren();
  if (matches.length) {
    list.append(node('strong','到期提醒 '));
    for (const t of matches) list.append(action(t.title,() => openEditor(t)));
  }
}
function render() {
  renderHeader(); renderTasks(); renderActivities(); renderReminders(); syncControls();
}
function resetDelete() {
  delete $('delete').dataset.confirm;
  $('delete').textContent = '删除任务';
}
function openEditor(task = null) {
  editing = task?.id ?? null;
  $('editor-title').textContent = task ? '编辑任务' : '新建任务';
  $('title').value = task?.title || ''; $('notes').value = task?.notes || '';
  $('due').value = task?.due ?? selectedDate; $('remind').value = task?.remind_at || '';
  $('delete').hidden = !task; resetDelete(); $('form-error').textContent = '';
  const original = state.activities.find(a => a.id === task?.activity_id);
  $('task-source').replaceChildren();
  if (original) {
    const link = externalLink(original.original_url, '查看活动原文 ↗');
    if (link) $('task-source').append(link);
  } else if (task?.activity_id) $('task-source').textContent = '这项活动已移出二课收件箱。';
  $('editor').showModal(); $('title').focus();
}
function externalLink(url,label) {
  try {
    const u = new URL(url);
    if (!['https:','http:'].includes(u.protocol)) return null;
    const a = node('a',label); a.href = u.href; a.target='_blank'; a.rel='noreferrer'; return a;
  } catch {return null;}
}
function openDetail(activity) {
  viewing = activity.id;
  $('detail-title').textContent = activity.title;
  $('detail-source').textContent = activity.source?.name || '第二课堂';
  $('detail-error').textContent = '';
  const content = $('detail-content'); content.replaceChildren();
  content.append(node('p',activity.brief_summary || activity.content_excerpt || ''));
  const dl = node('dl');
  for (const [label,v] of [['活动时间',activity.activity_time],['报名开始',activity.registration_start],['报名截止',activity.deadline],['地点',activity.location],['五育候选',activity.dimensions?.join('、')]]) {
    const value = typeof v === 'string' ? v : v?.raw || v?.normalized;
    if (value) dl.append(node('dt',label),node('dd',value));
  }
  content.append(dl);
  for (const [u,label] of [[activity.original_url,'查看原文 ↗'],[activity.signup_url,'前往报名 ↗']]) {
    const a = externalLink(u,label); if (a) content.append(a);
  }
  for (const m of activity.signup_media || []) {
    const img = node('img'); img.alt = m.role === 'qr'?'报名二维码':'活动海报'; img.loading='lazy';
    img.src = '/api/media/'+encodeURIComponent(m.media_id);
    img.addEventListener('error',() => img.replaceWith(node('p','报名图片暂时不可用，可查看原文。')));
    content.append(img);
  }
  if (activity.disclaimer) content.append(node('p',activity.disclaimer,'meta'));
  const imported = state.tasks.some(t => t.activity_id === viewing);
  $('import').disabled = imported; $('import').textContent = imported?'已加入我的任务':'加入我的任务';
  $('detail').showModal();
}
$('import').onclick = async () => {
  $('import').disabled = true;
  try {await load('/api/tasks','POST',{activity_id:viewing}); $('detail').close(); notice('已加入我的任务。');}
  catch (err) {$('detail-error').textContent=err.message; $('import').disabled=false;}
};
$('task-form').onsubmit = async e => {
  e.preventDefault();
  const payload = {title:$('title').value.trim(), notes:$('notes').value.trim(), due:$('due').value, remind_at:$('remind').value};
  if (!payload.title) {$('form-error').textContent = '请输入任务名称。'; return;}
  const btn = $('task-form').querySelector('[type=submit]'); btn.disabled=true;
  try {await load(editing === null?'/api/tasks':'/api/tasks/'+editing,editing === null?'POST':'PATCH',payload); $('editor').close(); notice('任务已保存。');}
  catch (err) {$('form-error').textContent = err.message;}
  finally {btn.disabled=false;}
};
$('delete').onclick = async () => {
  const b = $('delete');
  if (!b.dataset.confirm) {b.dataset.confirm='1'; b.textContent='确认删除这项任务';return;}
  b.disabled = true;
  try {await load('/api/tasks/'+editing,'DELETE'); $('editor').close(); notice('任务已删除。');}
  catch (err) {$('form-error').textContent=err.message;}
  finally {b.disabled=false;}
};
$('new-task').onclick = () => openEditor();
for (const b of document.querySelectorAll('[data-close]')) b.onclick = () => b.closest('dialog').close();
for (const b of $('filters').children) b.onclick = () => {filter=b.dataset.filter; renderTasks();};
$('clear-date').onclick = () => {selectedDate=''; renderTasks();};
$('sync').onclick = () => sync(); $('full-sync').onclick = () => sync(true);
$('search').oninput = () => {pageSize=20; renderActivities();};
$('next').onclick = () => {if(view()==='inbox'){pageSize+=20; renderActivities();}else location.hash='inbox';};
window.addEventListener('hashchange',() => {pageSize=20; notice(''); render(); window.scrollTo(0,0);});
render();
load().then(() => sync(false,false)).catch(() => notice('无法读取本地数据，请确认工作台已启动，然后刷新页面。'));
setInterval(() => {renderHeader(); renderReminders();},60000);
setInterval(() => {if(!document.hidden) sync(false,false);},180000);
