(() => {
  'use strict';

  // Key the Discord bot uses to keep this game's scores apart from the others.
  const GAME = 'universities';
  const CATEGORIES = [
    { key: 'university', label: '大學' },
    { key: 'tech', label: '科技大學' },
    { key: 'junior', label: '專科（護專）' },
  ];
  const REGIONS = [
    { key: 'all', label: '全台', counties: null },
    { key: 'taipei', label: '雙北', counties: ['臺北市', '新北市'] },
    { key: 'north', label: '北部', counties: ['基隆市', '臺北市', '新北市', '桃園市', '新竹市', '新竹縣', '宜蘭縣'] },
    { key: 'central', label: '中部', counties: ['苗栗縣', '臺中市', '彰化縣', '南投縣', '雲林縣'] },
    { key: 'south', label: '南部', counties: ['嘉義市', '嘉義縣', '臺南市', '高雄市', '屏東縣', '澎湖縣'] },
    { key: 'east', label: '東部', counties: ['花蓮縣', '臺東縣'] },
  ];
  // Kinmen is drawn in its own box so the main island can stay large.
  const INSET_COUNTY = '金門縣';
  // Matsu has no schools in the MOE list, so it is left off the map.
  const HIDDEN_COUNTIES = new Set(['連江縣']);
  const VIEW = { width: 800, height: 900 };
  const LABEL_ZOOM = 2.2;
  const FEED_SIZE = 6;
  const RANK_SIZE = 5;
  const TOAST_MS = 2600;
  const LOCAL_PLAYER = '本機';
  const RANKS = [
    [100, '全破，行走的招生簡章'],
    [80, '大學博覽會常客'],
    [60, '升學顧問等級'],
    [40, '考生家長程度'],
    [20, '只記得自己的學校'],
    [0, '先去翻一下招生簡章'],
  ];

  // Inside the shell page this game sits in an iframe and the shell owns the Discord connection.
  const embedded = window.parent !== window;

  const $ = (id) => document.getElementById(id);
  // Looked up on use, so a missing gamekit.js shows the load error instead of stopping the script.
  const norm = (text) => GameKit.norm(text);
  const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

  const state = {
    schools: [],
    byId: new Map(),
    aliasMap: new Map(),
    found: new Map(), // id -> player who found it
    scores: new Map(), // player -> schools found this round
    feed: [],
    latest: null,
    over: false,
    revealed: false,
    active: true, // false while another game's tab is on screen
    started: false, // the first answer attempt has happened
    bankedMs: 0, // time counted before the clock last paused
    runStart: null, // Date.now() when the clock last started running; null while paused or not started
    stoppedAt: 0,
    timerId: null,
    zoomK: 1,
  };
  const nodes = new Map(); // id -> { dot, label, bubble, inset, x, y }

  // ---------- timer ----------

  // The clock counts only while the game is on screen: it starts at the first answer attempt,
  // pauses when the shell switches to another game, and never runs again after the paper is handed in.
  function runTimer() {
    if (!state.started || state.over || !state.active || state.runStart !== null) return;
    state.runStart = Date.now();
    state.timerId = setInterval(renderTimer, 1000);
    renderTimer();
  }

  function pauseTimer() {
    if (state.runStart === null) return;
    state.bankedMs += Date.now() - state.runStart;
    state.runStart = null;
    clearInterval(state.timerId);
    state.timerId = null;
  }

  function startTimer() {
    state.started = true;
    runTimer();
  }

  function elapsed() {
    const running = state.runStart === null ? 0 : Date.now() - state.runStart;
    return Math.floor((state.bankedMs + running) / 1000);
  }

  function stopTimer() {
    pauseTimer();
    state.stoppedAt = elapsed();
  }

  function formatTime(sec) {
    const pad = (n) => String(n).padStart(2, '0');
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    return (h ? `${h}:${pad(m)}` : pad(m)) + `:${pad(sec % 60)}`;
  }

  function renderTimer() {
    $('timer').textContent = formatTime(state.over ? state.stoppedAt : elapsed());
  }

  // ---------- map ----------

  let svg;
  let zoomable;
  let insetLayer;
  let mainProj;
  let zoomBehavior;

  function drawMap(topo) {
    svg = d3.select('#map').attr('viewBox', `0 0 ${VIEW.width} ${VIEW.height}`);
    const counties = topojson.feature(topo, topo.objects.counties).features;
    const nameOf = (f) => norm(f.properties.COUNTYNAME);
    const main = counties.filter((f) => nameOf(f) !== INSET_COUNTY && !HIDDEN_COUNTIES.has(nameOf(f)));
    const inset = counties.find((f) => nameOf(f) === INSET_COUNTY);

    mainProj = d3.geoMercator().fitExtent([[20, 20], [VIEW.width - 20, VIEW.height - 20]],
      { type: 'FeatureCollection', features: main });
    const box = { x: 16, y: 16, w: 170, h: 120 };
    const insetProj = d3.geoMercator()
      .fitExtent([[box.x + 10, box.y + 26], [box.x + box.w - 10, box.y + box.h - 10]], inset);

    zoomable = svg.append('g');
    zoomable.append('g').selectAll('path').data(main).join('path')
      .attr('class', 'county').attr('d', d3.geoPath(mainProj));

    insetLayer = svg.append('g');
    insetLayer.append('rect').attr('class', 'inset-frame')
      .attr('x', box.x).attr('y', box.y).attr('width', box.w).attr('height', box.h).attr('rx', 3);
    insetLayer.append('text').attr('class', 'inset-title').attr('x', box.x + 10).attr('y', box.y + 18).text('金門');
    insetLayer.append('path').datum(inset).attr('class', 'county').attr('d', d3.geoPath(insetProj));

    // Labels go below the dots so a label's halo can never hide a school.
    const mainLabels = zoomable.append('g');
    const insetLabels = insetLayer.append('g');
    const layers = {
      main: { labels: mainLabels, dots: zoomable.append('g') },
      inset: { labels: insetLabels, dots: insetLayer.append('g') },
    };
    for (const s of state.schools) {
      const isInset = s.county === INSET_COUNTY;
      const [x, y] = (isInset ? insetProj : mainProj)([s.lon, s.lat]);
      const layer = isInset ? layers.inset : layers.main;
      const dot = layer.dots.append('ellipse')
        .attr('class', `dot ${s.category}`).attr('cx', x).attr('cy', y)
        .on('mouseenter', (event) => showTip(event, s.id))
        .on('mousemove', (event) => moveTip(event))
        .on('mouseleave', hideTip);
      const label = layer.labels.append('text').attr('class', 'label').attr('x', x).attr('y', y).text(s.short);
      nodes.set(s.id, { ...nodes.get(s.id), dot, label, inset: isInset, x, y });
    }

    zoomBehavior = d3.zoom()
      .scaleExtent([1, 14])
      // Some slack around the island so Taipei, at the top edge, can be dragged to the middle.
      .translateExtent([[-250, -250], [VIEW.width + 250, VIEW.height + 250]])
      .on('zoom', (event) => {
        zoomable.attr('transform', event.transform);
        state.zoomK = event.transform.k;
        // The Kinmen box only makes sense in the whole-island view; zoomed in it would hide schools.
        insetLayer.classed('away', state.zoomK > 1.15);
        // A drag or wheel by the player means no preset region is selected any more.
        if (event.sourceEvent) setRegionPressed(null);
        hideTip();
        updateScale();
      });
    svg.call(zoomBehavior).on('dblclick.zoom', null);
    $('zoomIn').onclick = () => svg.transition().duration(250).call(zoomBehavior.scaleBy, 1.6);
    $('zoomOut').onclick = () => svg.transition().duration(250).call(zoomBehavior.scaleBy, 1 / 1.6);
    renderRegions();
    updateScale();
  }

  function updateScale() {
    for (const [id, n] of nodes) {
      const scale = n.inset ? 1 : state.zoomK;
      const r = (state.found.has(id) ? 5.6 : 4.2) / Math.pow(scale, 0.75);
      n.dot.attr('rx', r * 0.82).attr('ry', r * 1.1);
      n.r = r * 1.1;
      n.scale = scale;
      n.fontSize = 12 / Math.pow(scale, 0.85);
      // The zoom scales strokes too, so the halo is divided by the scale to stay 3px on screen.
      n.label.attr('font-size', n.fontSize).style('stroke-width', `${3 / scale}px`);
      placeLabel(n, LABEL_SPOTS[0]);
      updateLabel(id);
    }
    declutterLabels();
  }

  let declutterQueued = false;

  const LABEL_GAP = 2;
  const overlaps = (a, b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
  // Where a label may sit around its dot, in the order they are tried.
  const LABEL_SPOTS = ['right', 'left', 'above', 'below'];

  function placeLabel(n, spot) {
    const gap = 2 / n.scale;
    const pos = {
      right: ['start', n.r + gap, n.fontSize * 0.35],
      left: ['end', -(n.r + gap), n.fontSize * 0.35],
      above: ['middle', 0, -(n.r + gap)],
      below: ['middle', 0, n.r + gap + n.fontSize * 0.85],
    }[spot];
    n.label.attr('text-anchor', pos[0]).attr('dx', pos[1]).attr('dy', pos[2]);
  }

  /**
   * Give each shown label the first spot around its dot that does not overlap a
   * label already placed or another school's dot; newest finds go first and
   * labels with no free spot are hidden until the player zooms in.
   */
  function declutterLabels() {
    if (declutterQueued) return;
    declutterQueued = true;
    // A timer rather than requestAnimationFrame, which never fires while the tab is hidden.
    setTimeout(() => {
      declutterQueued = false;
      const dots = [...nodes].map(([id, n]) => [id, n.dot.node().getBoundingClientRect()]);
      const newestFirst = [...state.found.keys()].reverse();
      const rest = state.schools.map((s) => s.id).filter((id) => !state.found.has(id));
      const placed = [];
      for (const id of [...newestFirst, ...rest]) {
        const n = nodes.get(id);
        const el = n.label.node();
        el.classList.remove('crowded');
        if (!el.classList.contains('show')) continue;
        let free = null;
        for (const spot of LABEL_SPOTS) {
          placeLabel(n, spot);
          const b = el.getBoundingClientRect();
          const r = { left: b.left - LABEL_GAP, right: b.right + LABEL_GAP, top: b.top - LABEL_GAP, bottom: b.bottom + LABEL_GAP };
          const hit = placed.some((p) => overlaps(r, p)) || dots.some(([other, d]) => other !== id && overlaps(r, d));
          if (!hit) {
            free = r;
            break;
          }
        }
        if (free) {
          placed.push(free);
        } else {
          placeLabel(n, LABEL_SPOTS[0]);
          el.classList.add('crowded');
        }
      }
    }, 0);
  }

  function updateLabel(id) {
    const n = nodes.get(id);
    const shown = state.found.has(id) || state.revealed;
    const visible = shown && (n.inset || state.zoomK >= LABEL_ZOOM || id === state.latest);
    n.label.classed('show', visible).classed('revealed', state.revealed && !state.found.has(id));
  }

  function renderRegions() {
    const wrap = $('regions');
    for (const region of REGIONS) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = region.label;
      button.dataset.region = region.key;
      button.setAttribute('aria-pressed', String(region.key === 'all'));
      button.onclick = () => zoomToRegion(region);
      wrap.append(button);
    }
  }

  function setRegionPressed(key) {
    for (const b of $('regions').children) b.setAttribute('aria-pressed', String(b.dataset.region === key));
  }

  function zoomToRegion(region) {
    let transform = d3.zoomIdentity;
    if (region.counties) {
      const pts = state.schools
        .filter((s) => region.counties.includes(s.county))
        .map((s) => mainProj([s.lon, s.lat]));
      const [x0, x1] = d3.extent(pts, (p) => p[0]);
      const [y0, y1] = d3.extent(pts, (p) => p[1]);
      const pad = 60;
      const k = Math.min(14, Math.max(1, Math.min(VIEW.width / (x1 - x0 + pad), VIEW.height / (y1 - y0 + pad))));
      transform = d3.zoomIdentity.translate(VIEW.width / 2, VIEW.height / 2).scale(k)
        .translate(-(x0 + x1) / 2, -(y0 + y1) / 2);
    }
    svg.transition().duration(reducedMotion() ? 0 : 500).call(zoomBehavior.transform, transform);
    setRegionPressed(region.key);
  }

  function ripple(id) {
    if (reducedMotion()) return;
    const n = nodes.get(id);
    const scale = n.inset ? 1 : state.zoomK;
    (n.inset ? insetLayer : zoomable).append('circle')
      .attr('class', 'ripple').attr('cx', n.x).attr('cy', n.y)
      .attr('r', 4 / scale).attr('stroke-width', 2.5).style('opacity', 1)
      .transition().duration(900).ease(d3.easeCubicOut)
      .attr('r', 34 / scale).style('opacity', 0)
      .remove();
  }

  // ---------- tooltip ----------

  function showTip(event, id) {
    const found = state.found.has(id);
    if (!found && !state.revealed) return;
    const s = state.byId.get(id);
    const who = found ? `${state.found.get(id)} 找到` : '沒有人找到';
    $('tip').innerHTML = `${escapeHtml(s.name)}<small>${escapeHtml(s.county)}，${escapeHtml(who)}</small>`;
    $('tip').classList.add('show');
    moveTip(event);
  }

  function moveTip(event) {
    const rect = $('mapWrap').getBoundingClientRect();
    $('tip').style.left = `${event.clientX - rect.left}px`;
    $('tip').style.top = `${event.clientY - rect.top}px`;
  }

  function hideTip() {
    $('tip').classList.remove('show');
  }

  // ---------- answer card ----------

  function renderBlocks() {
    const wrap = $('blocks');
    for (const { key, label } of CATEGORIES) {
      // North to south, so the rows read like the map.
      const schools = state.schools.filter((s) => s.category === key).sort((a, b) => b.lat - a.lat);
      const block = document.createElement('div');
      block.className = 'block';
      block.innerHTML = `<div class="block-head"><span class="ink ${key}"></span><span>${label}</span>` +
        `<span class="num" id="num-${key}"></span></div><div class="bubbles"></div>`;
      const row = block.querySelector('.bubbles');
      for (const s of schools) {
        const bubble = document.createElement('span');
        bubble.className = `bubble ${key}`;
        row.append(bubble);
        nodes.set(s.id, { ...nodes.get(s.id), bubble });
      }
      wrap.append(block);
    }
  }

  function renderCounts() {
    const total = state.schools.length;
    const found = state.found.size;
    const pct = total ? Math.round((found / total) * 1000) / 10 : 0;
    const digits = String(found).padStart(3, '0').split('');
    $('digits').innerHTML = digits.map((d) => `<span>${d}</span>`).join('');
    $('foundCount').textContent = String(found);
    $('totalCount').textContent = String(total);
    $('pctCount').textContent = `${pct}%`;
    for (const { key } of CATEGORIES) {
      const all = state.schools.filter((s) => s.category === key);
      const got = all.filter((s) => state.found.has(s.id)).length;
      $(`num-${key}`).textContent = `${got} / ${all.length}`;
    }

    const byCounty = new Map();
    for (const s of state.schools) {
      const c = byCounty.get(s.county) || { found: 0, total: 0 };
      c.total += 1;
      if (state.found.has(s.id)) c.found += 1;
      byCounty.set(s.county, c);
    }
    $('counties').innerHTML = [...byCounty]
      .sort((a, b) => b[1].total - a[1].total)
      .map(([name, c]) => `<span class="${c.found === c.total ? 'done' : ''}"><span>${name}</span><span>${c.found} / ${c.total}</span></span>`)
      .join('');
  }

  function addFeed(entry) {
    state.feed.unshift(entry);
    state.feed.length = Math.min(state.feed.length, FEED_SIZE);
    const marks = { correct: (e) => `✓ +${e.gained}`, already: () => '重複', wrong: () => '沒有' };
    $('feed').innerHTML = state.feed.map((e) =>
      `<li class="${e.status}"><span class="who">${escapeHtml(e.who)}</span>` +
      `<span class="what">${escapeHtml(e.what)}</span><span class="mark">${marks[e.status](e)}</span></li>`).join('');
    $('feedEmpty').hidden = true;
  }

  function renderRanking() {
    const top = [...state.scores].sort((a, b) => b[1] - a[1]).slice(0, RANK_SIZE);
    const best = top.length ? top[0][1] : 1;
    $('ranking').innerHTML = top.map(([who, n], i) =>
      `<li><span class="pos">${i + 1}</span><span>${escapeHtml(who)}</span><span>${n} 所</span>` +
      `<span class="bar"><span style="width:${(n / best) * 100}%"></span></span></li>`).join('');
    $('rankingEmpty').hidden = top.length > 0;
  }

  let toastTimer = null;

  function showToast(schools, who) {
    const toast = $('toast');
    $('toastName').textContent = schools.map((s) => s.name).join('、');
    $('toastWho').textContent = `${who} 答對`;
    toast.classList.remove('show');
    void toast.offsetWidth; // restart the check-mark animation
    toast.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove('show'), TOAST_MS);
  }

  function setFeedback(text, kind) {
    const el = $('feedback');
    el.textContent = text;
    el.className = `feedback ${kind}`;
  }

  // ---------- game ----------

  function unlock(id, who) {
    const previous = state.latest;
    state.found.set(id, who);
    state.latest = id;
    const n = nodes.get(id);
    // Found dots go on top so dense areas like Taipei still show them.
    n.dot.raise().classed('found', true);
    n.label.raise();
    n.bubble.classList.add('found', 'latest');
    n.bubble.title = state.byId.get(id).name;
    if (previous) {
      updateLabel(previous);
      nodes.get(previous).bubble.classList.remove('latest');
    }
    ripple(id);
  }

  /** Try one answer; returns the result the Discord bot expects. */
  function guess(raw, by = '') {
    const text = String(raw).trim();
    const who = by || LOCAL_PLAYER;
    const prefix = by ? `${by}：` : '';
    const result = (status, gained, message) => ({
      game: GAME, status, gained, message, found: state.found.size, total: state.schools.length,
    });
    if (!text) return result('wrong', 0, '');
    if (state.over) return result('wrong', 0, '已經交卷了');
    startTimer();

    const ids = state.aliasMap.get(norm(text));
    if (!ids) {
      const message = `「${text}」不在名單上`;
      setFeedback(prefix + message, 'no');
      addFeed({ who, what: text, status: 'wrong' });
      return result('wrong', 0, message);
    }
    const fresh = ids.filter((id) => !state.found.has(id));
    if (!fresh.length) {
      const names = ids.map((id) => state.byId.get(id).name).join('、');
      const message = `已經劃記過：${names}`;
      setFeedback(prefix + message, 'no');
      addFeed({ who, what: text, status: 'already' });
      return result('already', 0, message);
    }

    const schools = fresh.map((id) => state.byId.get(id));
    fresh.forEach((id) => unlock(id, who));
    state.scores.set(who, (state.scores.get(who) || 0) + fresh.length);
    updateScale();
    renderCounts();
    renderRanking();
    const message = `✓ ${schools.map((s) => s.name).join('、')}`;
    setFeedback(prefix + message, 'ok');
    addFeed({ who, what: schools.map((s) => s.short).join('、'), status: 'correct', gained: fresh.length });
    showToast(schools, who);
    const out = result('correct', fresh.length, message);
    if (state.found.size === state.schools.length) finish();
    return out;
  }

  function finish() {
    if (state.over) return;
    state.over = true;
    stopTimer();
    renderTimer();
    $('guessInput').disabled = true;
    $('guessButton').disabled = true;
    $('submitBtn').disabled = true;
    showReport();
  }

  function reveal() {
    if (state.revealed) return;
    state.revealed = true;
    const missed = [];
    for (const s of state.schools) {
      if (state.found.has(s.id)) continue;
      const n = nodes.get(s.id);
      n.dot.classed('revealed', true);
      n.bubble.classList.add('revealed');
      n.bubble.title = s.name;
      missed.push(s);
    }
    for (const id of nodes.keys()) updateLabel(id);
    declutterLabels();
    $('revealBtn').disabled = true;
    const order = CATEGORIES.map((c) => c.key);
    missed.sort((a, b) => order.indexOf(a.category) - order.indexOf(b.category) || b.lat - a.lat);
    $('missed').innerHTML = missed.map((s) => `<span title="${escapeHtml(s.county)}">${escapeHtml(s.name)}</span>`).join('');
    $('missedCount').textContent = `${missed.length} 所`;
    $('missedSection').hidden = missed.length === 0;
  }

  function reportSummary() {
    const total = state.schools.length;
    const found = state.found.size;
    const pct = Math.round((found / total) * 1000) / 10;
    const level = Math.round((found / total) * 15);
    return { total, found, pct, level, time: formatTime(state.stoppedAt) };
  }

  function showReport() {
    const r = reportSummary();
    const today = new Date().toLocaleDateString('zh-TW');
    $('rpMeta').textContent = `${today}，作答時間 ${r.time}，找到 ${r.found} 所（${r.pct}%）`;
    $('rpLevel').textContent = String(r.level);
    $('rpRows').innerHTML = CATEGORIES.map(({ key, label }) => {
      const all = state.schools.filter((s) => s.category === key);
      const got = all.filter((s) => state.found.has(s.id)).length;
      return `<tr><td>${label}</td><td class="n">${got}</td><td class="n">${all.length}</td></tr>`;
    }).join('') + `<tr><td>合計</td><td class="n">${r.found}</td><td class="n">${r.total}</td></tr>`;
    $('rpRank').textContent = RANKS.find(([min]) => r.pct >= min)[1];
    $('rpReveal').hidden = r.found === r.total || state.revealed;
    $('copyNote').textContent = '';
    $('reportOverlay').classList.add('show');
    $('rpRestart').focus();
  }

  async function copyReport() {
    const r = reportSummary();
    const text = `我在「全台大專校院大挑戰」找到 ${r.found} / ${r.total} 所（${r.pct}%），${r.level} 級分，作答時間 ${r.time}。`;
    try {
      await navigator.clipboard.writeText(text);
      $('copyNote').textContent = '已複製，可以直接貼到 Discord。';
    } catch (err) {
      console.error('[game] clipboard write failed', err);
      $('copyNote').textContent = `無法自動複製，請手動選取：${text}`;
    }
  }

  function closeReport() {
    $('reportOverlay').classList.remove('show');
  }

  function bindUi() {
    const input = $('guessInput');
    input.addEventListener('input', startTimer);
    input.addEventListener('animationend', () => input.classList.remove('shake'));
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') input.value = '';
    });
    $('guessForm').addEventListener('submit', (event) => {
      event.preventDefault();
      const res = guess(input.value);
      if (res.status === 'correct') {
        input.value = '';
      } else if (input.value.trim()) {
        input.select();
        input.classList.add('shake');
      }
      input.focus();
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === '/' && document.activeElement !== input && !input.disabled) {
        event.preventDefault();
        input.focus();
      }
      if (event.key === 'Escape') closeReport();
    });
    $('submitBtn').onclick = () => {
      if (confirm('確定交卷？交卷後就不能再作答了。')) finish();
    };
    $('revealBtn').onclick = () => {
      if (state.over || confirm('公布所有還沒找到的學校？成績會以目前的進度結算。')) {
        finish();
        reveal();
        closeReport();
      }
    };
    $('rpReveal').onclick = () => {
      reveal();
      closeReport();
    };
    $('rpCopy').onclick = copyReport;
    $('rpRestart').onclick = () => location.reload();
    $('reportOverlay').addEventListener('click', (event) => {
      if (event.target === event.currentTarget) closeReport();
    });
  }

  // ---------- shell page interface ----------

  function setStatus(text, kind) {
    const el = $('discordStatus');
    el.textContent = text;
    el.className = `status ${kind || ''}`;
  }

  /** The shell shows this game (true) or another one (false); the clock runs only while it is shown. */
  function setActive(active) {
    state.active = Boolean(active);
    if (state.active) {
      runTimer();
      const input = $('guessInput');
      // Disabled while loading and after the paper is handed in; focusing it then does nothing.
      if (!input.disabled) input.focus();
    } else {
      pauseTimer();
      renderTimer();
    }
  }

  let resolveReady;
  let rejectReady;
  // Settles once the data is loaded and the map is drawn; the shell holds Discord guesses until then.
  const ready = new Promise((resolve, reject) => {
    resolveReady = resolve;
    rejectReady = reject;
  });
  // The error is already logged and shown by init(); this keeps a page nobody awaits from also
  // reporting an unhandled rejection.
  ready.catch(() => {});

  // Set while the script runs, not after the data loads: the shell looks for it as soon as the frame loads.
  window.gameApi = { key: GAME, ready, guess, setActive, setDiscordStatus: setStatus };

  // ---------- start ----------

  async function loadJson(path) {
    const res = await fetch(path);
    if (!res.ok) throw new Error(`${path}: HTTP ${res.status}`);
    return res.json();
  }

  async function init() {
    bindUi();
    try {
      const [schools, topo] = await Promise.all([loadJson('schools.json'), loadJson('counties-10t.json')]);
      state.schools = schools;
      for (const s of schools) {
        state.byId.set(s.id, s);
        for (const alias of s.aliases) {
          const ids = state.aliasMap.get(alias) || [];
          ids.push(s.id);
          state.aliasMap.set(alias, ids);
        }
      }
      renderBlocks();
      drawMap(topo);
      renderCounts();
      $('mapStatus').remove();
      for (const id of ['guessInput', 'guessButton', 'revealBtn', 'submitBtn']) $(id).disabled = false;
      if (state.active) $('guessInput').focus();
      resolveReady();
    } catch (err) {
      console.error('[game] failed to load', err);
      const status = $('mapStatus');
      status.classList.add('error');
      status.textContent = `載入失敗：${err.message}。請確認 bot 正在執行，並透過 http://127.0.0.1:8766/ 開啟這個頁面。`;
      // Inside the shell the header status belongs to the shell's connection, not to this failure.
      if (!embedded) setStatus('未連線', 'off');
      rejectReady(err);
      return;
    }
    // Only take Discord guesses once the answers are loaded. Inside the shell page its connection serves every game.
    if (!embedded) startBridge();
  }

  function startBridge() {
    try {
      GameKit.connectBridge({ getGame: () => GAME, onGuess: guess, onStatus: setStatus });
    } catch (err) {
      console.error('[game] cannot start the Discord connection', err);
      setStatus('未連線（無法啟動連線）', 'off');
    }
  }

  init();
})();
