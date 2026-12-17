'use strict';
const byId = id => document.getElementById(id);
const key = byId('key');
const cells = Array.from(byId('cells').children);
const demo = byId('demo');
const submit = byId('submit');
let interval;
let busy = false;

async function request(path, data) {
  let response;
  try {
    response = await fetch(path, {
      method: data ? 'POST' : 'GET',
      headers: data ? {'Content-Type':'application/json'} : {},
      body: data ? JSON.stringify(data) : undefined,
      signal: AbortSignal.timeout(12000)
    });
  } catch {
    throw new Error('Сервер не отвечает. Проверьте окно запуска.');
  }
  const value = await response.json();
  if (!response.ok) throw new Error(value.detail || 'Не удалось обработать запрос.');
  return value;
}

function render() {
  const pos = Math.min(key.selectionStart ?? key.value.length, 5);
  cells.forEach((cell, index) => {
    cell.textContent = key.value[index] || '';
    cell.classList.toggle('current', pos === index);
  });
  submit.disabled = busy || key.value.length !== 6;
  demo.disabled = busy;
  byId('paste').disabled = busy;
  key.readOnly = busy;
}

function setError(text) {
  byId('error').textContent = text;
  byId('pins').classList.toggle('wrong', !!text);
  key.setAttribute('aria-invalid', String(!!text));
}

function resetCode() {
  clearInterval(interval);
  byId('reply').hidden = true;
  byId('digits').textContent = '';
  byId('requestText').textContent = 'Получить демо-код';
  key.value = '';
  setError('');
  render();
}

key.addEventListener('input', () => {
  const clean = key.value.replace(/\D/g,'').slice(0,6);
  if (key.value !== clean) key.value = clean;
  setError('');
  render();
});
key.addEventListener('click', event => {
  const x = event.clientX - key.getBoundingClientRect().left;
  const pos = Math.max(0, Math.min(5, Math.floor(6*x/key.clientWidth)));
  key.setSelectionRange(pos, pos+1);
  render();
});
key.addEventListener('keyup', render);
key.addEventListener('focus', render);
key.addEventListener('paste', event => {
  event.preventDefault();
  if (busy) return;
  key.value = event.clipboardData.getData('text').replace(/\D/g,'').slice(0,6);
  setError('');
  render();
});

demo.addEventListener('click', async () => {
  busy = true;
  resetCode();
  try {
    const data = await request('/demo/start', {});
    const deadline = Date.now() + 180000;
    byId('digits').textContent = data.key;
    byId('reply').hidden = false;
    byId('requestText').textContent = 'Получить новый код';
    const tick = () => {
      const t = Math.ceil((deadline - Date.now())/1000);
      if (t <= 0) {
        resetCode();
        setError('Срок действия кода истёк. Получите новый.');
      } else {
        byId('when').textContent = 'Демобот · ' + Math.floor(t/60) + ':' + String(t%60).padStart(2,'0');
      }
    };
    tick();
    interval = setInterval(tick, 1000);
    key.focus();
  } catch (e) { setError(e.message); }
  finally { busy = false; render(); }
});

byId('paste').addEventListener('click', () => {
  key.value = byId('digits').textContent;
  setError('');
  render();
  submit.focus();
});

byId('form').addEventListener('submit', async event => {
  event.preventDefault();
  if (busy || key.value.length !== 6) return;
  busy = true;
  byId('action').textContent = 'Проверяем…';
  render();
  try {
    const user = await request('/auth', {key:key.value});
    resetCode();
    byId('first').textContent = user.first_name;
    byId('last').textContent = user.last_name || 'Не указана';
    byId('username').textContent = user.username ? '@' + user.username : 'Не указан';
    byId('initials').textContent = [user.first_name,user.last_name]
      .map(value => Array.from(value || '')[0] || '').join('').toUpperCase();
    const photo = byId('photo');
    photo.hidden = true;
    photo.onload = () => { photo.hidden = false; };
    photo.onerror = () => { photo.hidden = true; };
    if (user.avatar) photo.src = user.avatar;
    byId('LoginWindow').hidden = true;
    byId('MainWindow').hidden = false;
    document.title = 'Парус · Мой профиль';
    byId('profileTitle').focus();
  } catch (e) {
    setError(e.message);
    key.value = '';
    key.focus();
  } finally {
    busy = false;
    byId('action').textContent = 'Войти';
    render();
  }
});

byId('logout').addEventListener('click', () => {
  byId('MainWindow').hidden = true;
  byId('LoginWindow').hidden = false;
  byId('photo').removeAttribute('src');
  byId('photo').hidden = true;
  for (const id of ['first','last','username','initials']) byId(id).textContent = '';
  document.title = 'Парус · Вход';
  resetCode();
  (demo.hidden ? byId('openBot') : demo).focus();
});

request('/config').then(cfg => {
  byId('mode').textContent = cfg.demo ? 'Деморежим' : 'Telegram';
  byId('mode').classList.toggle('live', !cfg.demo);
  if (cfg.demo) {
    byId('subtitle').textContent = 'Получите код у демобота и введите его ниже. Аккаунт Telegram не нужен.';
    demo.hidden = false;
  } else {
    byId('subtitle').textContent = 'Отправьте боту команду /start и введите код из его ответа.';
    byId('openBot').href = cfg.bot_url;
    byId('openBot').hidden = false;
  }
  resetCode();
}).catch(e => { byId('subtitle').textContent = e.message; });
