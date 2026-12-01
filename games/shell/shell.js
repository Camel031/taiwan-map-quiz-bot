// Shell page: one tab per game, one iframe per game, and the single Discord bridge connection.
(() => {
  'use strict';

  const REGISTRY_URL = '/shell/games.json';
  // The only statuses a game may return from guess(); see the contract in shared/gamekit.js.
  const GUESS_STATUSES = ['correct', 'already', 'wrong'];

  const tabsEl = document.getElementById('tabs');
  const stageEl = document.getElementById('stage');
  const messageEl = document.getElementById('shellMessage');
  const noticeEl = document.getElementById('gameNotice');
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

  const games = new Map(); // key -> registry entry
  const frames = new Map(); // key -> { iframe, loaded }
  // gameApi object -> 'pending' | 'ready' | 'failed'. Keyed by the object, so a game
  // that reloads itself (new gameApi) starts over as pending.
  const readiness = new WeakMap();
  let current = null;
  let bridge = null;
  let discordStatus = { text: '連線中', kind: '' };

  // ---------- talking to the games ----------

  // Always read gameApi afresh: a game reloading its own frame replaces it.
  function apiOf(key) {
    const frame = frames.get(key);
    if (!frame) return null;
    try {
      const win = frame.iframe.contentWindow;
      return (win && win.gameApi) || null;
    } catch (err) {
      console.error(`[shell] cannot reach the ${key} frame`, err);
      return null;
    }
  }

  function readinessOf(key, api) {
    if (!readiness.has(api)) {
      readiness.set(api, 'pending');
      Promise.resolve(api.ready).then(
        () => {
          readiness.set(api, 'ready');
          refreshStage();
        },
        (err) => {
          readiness.set(api, 'failed');
          console.error(`[shell] ${key} failed to load`, err);
          refreshStage();
        },
      );
    }
    return readiness.get(api);
  }

  function callGame(key, method, ...args) {
    const api = apiOf(key);
    if (!api || typeof api[method] !== 'function') return;
    try {
      api[method](...args);
    } catch (err) {
      console.error(`[shell] ${key}.${method} failed`, err);
    }
  }

  // Discord guesses go to the game on screen at the moment they arrive.
  function answer(text, author) {
    const api = apiOf(current);
    if (!api || typeof api.guess !== 'function') return { error: 'game is loading' };
    const state = readinessOf(current, api);
    if (state === 'failed') return { error: 'game failed to load' };
    if (state !== 'ready') return { error: 'game is loading' };
    const result = api.guess(text, author);
    // Catch a game that breaks the contract here, before the bot scores its answer.
    if (!result || typeof result !== 'object' || !GUESS_STATUSES.includes(result.status)) {
      console.error(`[shell] ${current} returned an invalid result for a guess`, result);
      return { error: 'game returned an invalid result' };
    }
    return result;
  }

  function setDiscordStatus(text, kind) {
    discordStatus = { text, kind };
    if (current) callGame(current, 'setDiscordStatus', text, kind);
  }

  // ---------- frames ----------

  function createFrame(key) {
    const game = games.get(key);
    const iframe = document.createElement('iframe');
    iframe.className = 'game-frame';
    iframe.title = game.title;
    iframe.dataset.game = key;
    iframe.src = game.path;
    const frame = { iframe, loaded: false };
    // Fires again whenever the game reloads itself (for example its own restart button).
    iframe.addEventListener('load', () => onFrameLoad(key));
    frames.set(key, frame);
    stageEl.append(iframe);
    return frame;
  }

  function onFrameLoad(key) {
    frames.get(key).loaded = true;
    const api = apiOf(key);
    if (api) readinessOf(key, api);
    else console.error(`[shell] ${key} has no gameApi; Discord guesses get "game is loading"`);
    if (key === current) {
      callGame(key, 'setActive', true);
      callGame(key, 'setDiscordStatus', discordStatus.text, discordStatus.kind);
    } else {
      callGame(key, 'setActive', false);
    }
    refreshStage();
  }

  // ---------- shell states ----------

  function showMessage(text, kind) {
    messageEl.textContent = text;
    messageEl.className = kind ? `message ${kind}` : 'message';
    messageEl.hidden = false;
  }

  // Loading cover until the current frame has loaded, and a notice when the game cannot take guesses.
  function refreshStage() {
    const frame = frames.get(current);
    if (!frame) return;
    const { title } = games.get(current);
    if (frame.loaded) messageEl.hidden = true;
    else showMessage(`「${title}」載入中…`);

    let notice = '';
    const api = apiOf(current);
    if (frame.loaded && !api) {
      notice = `「${title}」沒有提供作答介面，Discord 的答案暫時送不進這個遊戲。`;
    } else if (api && readiness.get(api) === 'failed') {
      notice = `「${title}」載入失敗，Discord 的答案暫時送不進這個遊戲。請重新整理頁面再試一次。`;
    }
    noticeEl.textContent = notice;
    noticeEl.hidden = !notice;
  }

  // ---------- tabs ----------

  function renderTabs(list) {
    for (const game of list) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'tab';
      button.dataset.game = game.key;
      button.textContent = game.title;
      if (game.ready) {
        button.addEventListener('click', () => select(game.key));
      } else {
        button.disabled = true;
        const badge = document.createElement('span');
        badge.className = 'badge';
        badge.textContent = '製作中';
        button.append(' ', badge);
      }
      tabsEl.append(button);
    }
  }

  function scrollTabIntoView(button) {
    button.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: reduceMotion.matches ? 'auto' : 'smooth' });
  }

  function markCurrentTab() {
    for (const button of tabsEl.querySelectorAll('.tab')) {
      if (button.dataset.game === current) {
        button.setAttribute('aria-current', 'true');
        scrollTabIntoView(button);
      } else {
        button.removeAttribute('aria-current');
      }
    }
  }

  // The bar scrolls sideways when it is narrower than its tabs. When its width changes (window
  // resize, rotating a phone), keep the current tab in view so the viewer still sees which game is on.
  function watchTabBarWidth() {
    if (typeof ResizeObserver !== 'function') return;
    new ResizeObserver(() => {
      const button = tabsEl.querySelector('.tab[aria-current="true"]');
      if (button) scrollTabIntoView(button);
    }).observe(tabsEl);
  }

  function select(key) {
    if (key === current) return;
    const previous = current;
    current = key;
    if (previous) callGame(previous, 'setActive', false);
    const frame = frames.get(key) || createFrame(key);
    // Show the frame first: setActive(true) focuses its input, which a hidden frame cannot take.
    for (const [k, f] of frames) f.iframe.classList.toggle('active', k === key);
    // A frame created just now gets setActive(true) from its load event instead.
    if (frame.loaded) callGame(key, 'setActive', true);
    markCurrentTab();
    if (location.hash !== `#${key}`) location.hash = `#${key}`;
    if (bridge) bridge.hello();
    if (frame.loaded) callGame(key, 'setDiscordStatus', discordStatus.text, discordStatus.kind);
    refreshStage();
  }

  function isPlayable(key) {
    const game = games.get(key);
    return Boolean(game && game.ready);
  }

  // Back/forward and hand-edited URLs: follow a playable game, otherwise put the URL back.
  function onHashChange() {
    const key = location.hash.slice(1);
    if (isPlayable(key)) select(key);
    else if (current) history.replaceState(null, '', `#${current}`);
  }

  // ---------- start ----------

  function validEntries(list) {
    const entries = [];
    for (const entry of list) {
      const ok = entry && typeof entry.key === 'string' && entry.key && typeof entry.title === 'string'
        && typeof entry.path === 'string' && !games.has(entry.key);
      if (!ok) {
        console.error('[shell] skipping bad games.json entry', entry);
        continue;
      }
      const game = { key: entry.key, title: entry.title, path: entry.path, ready: entry.ready === true };
      games.set(game.key, game);
      entries.push(game);
    }
    return entries;
  }

  async function loadRegistry() {
    const res = await fetch(REGISTRY_URL, { cache: 'no-cache' });
    if (!res.ok) throw new Error(`${REGISTRY_URL}: HTTP ${res.status}`);
    const list = await res.json();
    if (!Array.isArray(list)) throw new Error(`${REGISTRY_URL} is not a list`);
    return list;
  }

  async function start() {
    let list;
    try {
      list = await loadRegistry();
    } catch (err) {
      console.error('[shell] failed to load the game list', err);
      showMessage(`無法載入遊戲列表（${err.message}）。請確認 bot 正在執行，然後重新整理頁面。`, 'error');
      return;
    }
    const entries = validEntries(list);
    renderTabs(entries);
    const playable = entries.filter((game) => game.ready);
    if (!playable.length) {
      showMessage(entries.length ? '所有遊戲都還在製作中，目前沒有可以玩的遊戲。' : '遊戲列表是空的，目前沒有可以玩的遊戲。');
      return;
    }

    const wanted = location.hash.slice(1);
    const first = isPlayable(wanted) ? wanted : playable[0].key;
    // Fix a missing or unplayable hash without leaving it in the history.
    if (first !== wanted) history.replaceState(null, '', `#${first}`);
    select(first);
    window.addEventListener('hashchange', onHashChange);
    try {
      bridge = GameKit.connectBridge({ getGame: () => current, onGuess: answer, onStatus: setDiscordStatus });
    } catch (err) {
      console.error('[shell] cannot start the Discord connection', err);
      setDiscordStatus('未連線（無法啟動連線）', 'off');
    }
  }

  watchTabBarWidth();
  start();
})();
