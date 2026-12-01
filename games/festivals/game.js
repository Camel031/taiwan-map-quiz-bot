(() => {
  'use strict';

  // Key the Discord bot uses to keep this game's scores apart from the others.
  const GAME = 'festivals';
  const REGULAR_POINTS = 1;
  const BONUS_POINTS = 2;
  // What each of the three hints in festivals.json says, in the order they are shown.
  const HINT_LABELS = ['年份與類型', '第一個字與字數', '場地'];
  const REGIONS = [
    { key: 'all', label: '全台', counties: null },
    { key: 'taipei', label: '雙北', counties: ['臺北市', '新北市'] },
    { key: 'north', label: '北部', counties: ['基隆市', '臺北市', '新北市', '桃園市', '新竹市', '新竹縣', '宜蘭縣'] },
    { key: 'central', label: '中部', counties: ['苗栗縣', '臺中市', '彰化縣', '南投縣', '雲林縣'] },
    { key: 'south', label: '南部', counties: ['嘉義市', '嘉義縣', '臺南市', '高雄市', '屏東縣', '澎湖縣'] },
    { key: 'east', label: '東部', counties: ['花蓮縣', '臺東縣'] },
  ];
  // Kinmen and Matsu have no festival on the list, so they are left off the map and the main island can
  // stay large. A festival added in one of them needs its county taken off this list.
  const HIDDEN_COUNTIES = new Set(['金門縣', '連江縣']);
  const VIEW = { width: 800, height: 900 };
  const LABEL_ZOOM = 2.2;
  // Longer names get a shorter map label; the band and the tooltip show the full name.
  const LABEL_MAX = 12;
  const LABEL_LATIN_MAX = 16;
  const FEED_SIZE = 6;
  const RANK_SIZE = 5;
  const TOAST_MS = 2600;
  const LOCAL_PLAYER = '本機';
  // Dot radii in map units at zoom 1.
  const PENDING_R = 4.6;
  const FOUND_R = 5.8;
  // Festivals closer than this (map units, roughly 500 m) would still overlap at full zoom,
  // so they are drawn on a small ring around their shared spot.
  const CLUSTER_UNITS = 1.5;
  // A click within this many screen pixels of a dot counts as a click on it.
  const CLICK_SLOP = 14;
  const CIRCLE_PATH = 'M1,0A1,1 0 1,1 -1,0A1,1 0 1,1 1,0Z';
  const STAR_OUTER = 1.55;
  const STAR_PATH = starPath(STAR_OUTER, 0.66);
  const RANKS = [
    [100, '全破，行走的音樂祭年鑑'],
    [80, '每年都在排隊換手環'],
    [60, '音樂祭常客'],
    [40, '偶爾搶早鳥票'],
    [20, '只去過一兩場'],
    [0, '先去買一張票吧'],
  ];

  // Inside the shell page this game sits in an iframe and the shell owns the Discord connection.
  const embedded = window.parent !== window;

  const $ = (id) => document.getElementById(id);
  // Looked up on use, so a missing gamekit.js shows the load error instead of stopping the script.
  const norm = (text) => GameKit.norm(text);
  const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

  const state = {
    rows: [], // every festival, regular and Bonus
    regular: [], // the ones that count towards found / total
    byId: new Map(),
    aliasMap: new Map(), // normalized answer -> ids
    found: new Map(), // id -> player who found it, in the order found
    foundRegular: 0,
    foundBonus: 0,
    scores: new Map(), // player -> points this round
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
    hintLevel: new Map(), // id -> number of hints shown so far
    hintId: null, // festival whose hint card is open
  };
  const nodes = new Map(); // id -> { dot, label, ax, ay, x, y, r, reach, scale, fontSize, cluster }

  function starPath(outer, inner) {
    let d = '';
    for (let i = 0; i < 10; i += 1) {
      const radius = i % 2 ? inner : outer;
      const angle = -Math.PI / 2 + (i * Math.PI) / 5;
      d += `${i ? 'L' : 'M'}${(radius * Math.cos(angle)).toFixed(3)},${(radius * Math.sin(angle)).toFixed(3)}`;
    }
    return `${d}Z`;
  }

  /** A map label short enough to read; mixed names keep their Chinese part. */
  function labelText(name) {
    if (name.length <= LABEL_MAX) return name;
    const han = name.split(/\s+/).filter((part) => /\p{Script=Han}/u.test(part));
    if (han.length) return han.join('');
    let out = '';
    for (const word of name.split(/\s+/)) {
      const next = out ? `${out} ${word}` : word;
      if (next.length > LABEL_LATIN_MAX) break;
      out = next;
    }
    return out === name ? name : `${out || name.slice(0, LABEL_MAX)}…`;
  }

  const isBonus = (id) => state.byId.get(id).bonus;
  // Bonus festivals stay off the map until someone answers them or the answers are revealed.
  const isShown = (id) => !isBonus(id) || state.found.has(id) || state.revealed;
  // A dot that still offers hints.
  const isPending = (id) => !isBonus(id) && !state.found.has(id) && !state.revealed && !state.over;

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
  let proj;
  let zoomBehavior;

  function drawMap(topo) {
    svg = d3.select('#map').attr('viewBox', `0 0 ${VIEW.width} ${VIEW.height}`);
    const drawn = topojson.feature(topo, topo.objects.counties).features
      .filter((f) => !HIDDEN_COUNTIES.has(norm(f.properties.COUNTYNAME)));

    proj = d3.geoMercator().fitExtent([[20, 20], [VIEW.width - 20, VIEW.height - 20]],
      { type: 'FeatureCollection', features: drawn });

    zoomable = svg.append('g');
    zoomable.append('g').selectAll('path').data(drawn).join('path')
      .attr('class', 'county').attr('d', d3.geoPath(proj));

    // Labels go below the dots so a label's halo can never hide a festival.
    const labels = zoomable.append('g');
    const dots = zoomable.append('g');
    for (const f of state.rows) {
      const [x, y] = proj([f.lon, f.lat]);
      const dot = dots.append('path')
        .attr('class', `dot ${f.status}${f.bonus ? ' bonus' : ''}`)
        .attr('d', f.bonus ? STAR_PATH : CIRCLE_PATH)
        .attr('data-id', f.id)
        .on('mouseenter', (event) => showTip(event, f.id))
        .on('mousemove', (event) => moveTip(event))
        .on('mouseleave', hideTip)
        .on('keydown', (event) => {
          if (event.key !== 'Enter' && event.key !== ' ') return;
          event.preventDefault();
          showHint(f.id);
        });
      const label = labels.append('text').attr('class', 'label').text(labelText(f.name));
      nodes.set(f.id, { dot, label, ax: x, ay: y, x, y });
      syncPin(f.id);
    }
    assignClusters();

    zoomBehavior = d3.zoom()
      .scaleExtent([1, 14])
      // Some slack around the island so Taipei, at the top edge, can be dragged to the middle.
      .translateExtent([[-250, -250], [VIEW.width + 250, VIEW.height + 250]])
      // A press that wobbles a few pixels is still a click on a dot, not a drag.
      .clickDistance(5)
      .on('zoom', (event) => {
        zoomable.attr('transform', event.transform);
        state.zoomK = event.transform.k;
        // A drag or wheel by the player means no preset region is selected any more.
        if (event.sourceEvent) setRegionPressed(null);
        hideTip();
        updateScale();
        placeHintCard();
      });
    svg.call(zoomBehavior).on('dblclick.zoom', null);
    svg.on('click.hint', onMapClick);
    const zoomBy = (factor) => svg.transition().duration(reducedMotion() ? 0 : 250).call(zoomBehavior.scaleBy, factor);
    $('zoomIn').onclick = () => zoomBy(1.6);
    $('zoomOut').onclick = () => zoomBy(1 / 1.6);
    renderRegions();
    updateScale();
  }

  /** Group festivals that sit on (almost) the same spot, so they can be spread on a ring. */
  function assignClusters() {
    const ids = [...nodes.keys()];
    const parent = new Map(ids.map((id) => [id, id]));
    const find = (id) => (parent.get(id) === id ? id : find(parent.get(id)));
    for (let i = 0; i < ids.length; i += 1) {
      for (let j = i + 1; j < ids.length; j += 1) {
        const a = nodes.get(ids[i]);
        const b = nodes.get(ids[j]);
        if (Math.hypot(a.ax - b.ax, a.ay - b.ay) < CLUSTER_UNITS) {
          parent.set(find(ids[i]), find(ids[j]));
        }
      }
    }
    const groups = new Map();
    for (const id of ids) {
      const root = find(id);
      if (!groups.has(root)) groups.set(root, []);
      groups.get(root).push(id);
    }
    for (const members of groups.values()) {
      const cluster = {
        members,
        cx: d3.mean(members, (id) => nodes.get(id).ax),
        cy: d3.mean(members, (id) => nodes.get(id).ay),
      };
      for (const id of members) nodes.get(id).cluster = cluster;
    }
  }

  /** Put the shown members of a cluster on a ring wide enough that their dots do not touch. */
  function placeCluster(cluster) {
    const shown = cluster.members.filter(isShown);
    if (shown.length < 2) return;
    const scale = nodes.get(shown[0]).scale;
    const gap = (1.3 * FOUND_R) / Math.pow(scale, 0.75);
    const radius = gap / Math.sin(Math.PI / shown.length);
    shown.forEach((id, i) => {
      const angle = -Math.PI / 2 + (2 * Math.PI * i) / shown.length;
      const n = nodes.get(id);
      n.x = cluster.cx + radius * Math.cos(angle);
      n.y = cluster.cy + radius * Math.sin(angle);
    });
  }

  function updateScale() {
    for (const [id, n] of nodes) {
      const scale = state.zoomK;
      n.scale = scale;
      n.r = (state.found.has(id) ? FOUND_R : PENDING_R) / Math.pow(scale, 0.75);
      n.reach = n.r * (isBonus(id) ? STAR_OUTER : 1);
      n.fontSize = 12 / Math.pow(scale, 0.85);
      n.x = n.ax;
      n.y = n.ay;
    }
    const placed = new Set();
    for (const n of nodes.values()) {
      if (placed.has(n.cluster)) continue;
      placed.add(n.cluster);
      placeCluster(n.cluster);
    }
    for (const [id, n] of nodes) {
      n.dot.attr('transform', `translate(${n.x},${n.y}) scale(${n.r})`);
      // The zoom scales strokes too, so the halo is divided by the scale to stay 3px on screen.
      n.label.attr('x', n.x).attr('y', n.y)
        .attr('font-size', n.fontSize).style('stroke-width', `${3 / n.scale}px`);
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
      right: ['start', n.reach + gap, n.fontSize * 0.35],
      left: ['end', -(n.reach + gap), n.fontSize * 0.35],
      above: ['middle', 0, -(n.reach + gap)],
      below: ['middle', 0, n.reach + gap + n.fontSize * 0.85],
    }[spot];
    n.label.attr('text-anchor', pos[0]).attr('dx', pos[1]).attr('dy', pos[2]);
  }

  /**
   * Give each shown label the first spot around its dot that does not overlap a
   * label already placed or another festival's dot; newest finds go first and
   * labels with no free spot are hidden until the player zooms in.
   */
  function declutterLabels() {
    if (declutterQueued) return;
    declutterQueued = true;
    // A timer rather than requestAnimationFrame, which never fires while the tab is hidden.
    setTimeout(() => {
      declutterQueued = false;
      const shownIds = [...nodes.keys()].filter(isShown);
      const dots = shownIds.map((id) => [id, nodes.get(id).dot.node().getBoundingClientRect()]);
      const newestFirst = [...state.found.keys()].reverse();
      const rest = shownIds.filter((id) => !state.found.has(id));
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
    const visible = shown && (state.zoomK >= LABEL_ZOOM || id === state.latest);
    n.label.classed('show', visible).classed('revealed', state.revealed && !state.found.has(id));
  }

  /** Bring a dot's classes and keyboard access in line with the game state. */
  function syncPin(id) {
    const n = nodes.get(id);
    const f = state.byId.get(id);
    const found = state.found.has(id);
    const pending = isPending(id);
    n.dot
      .classed('found', found)
      .classed('revealed', state.revealed && !found)
      .classed('unseen', !isShown(id))
      .classed('pending', pending)
      .attr('tabindex', pending ? 0 : null)
      .attr('role', pending ? 'button' : null)
      .attr('aria-label', pending ? `${f.city}的待答音樂祭，按 Enter 看提示` : null);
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
    // Only festivals already on the map, so the framing gives away no hidden Bonus spot.
    const pts = region.counties
      ? state.rows.filter((f) => region.counties.includes(f.city) && isShown(f.id)).map((f) => proj([f.lon, f.lat]))
      : [];
    if (pts.length) {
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
    zoomable.append('circle')
      .attr('class', `ripple${isBonus(id) ? ' bonus' : ''}`).attr('cx', n.x).attr('cy', n.y)
      .attr('r', 4 / n.scale).attr('stroke-width', 2.5).style('opacity', 1)
      .transition().duration(900).ease(d3.easeCubicOut)
      .attr('r', 34 / n.scale).style('opacity', 0)
      .remove();
  }

  // ---------- tooltip ----------

  function statusText(f) {
    if (f.status === 'active') return `${f.first_year} 年起，仍在辦`;
    return f.first_year === f.last_year ? `${f.first_year} 年，已停辦` : `${f.first_year} 至 ${f.last_year} 年，已停辦`;
  }

  function showTip(event, id) {
    const found = state.found.has(id);
    if (!found && !state.revealed) return;
    const f = state.byId.get(id);
    const who = found ? `${state.found.get(id)} 找到` : '沒有人找到';
    const parts = [f.bonus ? 'Bonus' : '', f.city, statusText(f), who].filter(Boolean);
    $('tip').innerHTML = `${escapeHtml(f.name)}<small>${escapeHtml(parts.join('，'))}</small>`;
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

  // ---------- hint card ----------

  /** The shown dot closest to a screen point, if the point is close enough to it. */
  function nearestPin(x, y) {
    let best = null;
    let bestDist = Infinity;
    for (const [id, n] of nodes) {
      if (!isShown(id)) continue;
      const b = n.dot.node().getBoundingClientRect();
      const dist = Math.hypot(b.left + b.width / 2 - x, b.top + b.height / 2 - y);
      if (dist <= Math.max(CLICK_SLOP, b.width / 2 + 4) && dist < bestDist) {
        best = id;
        bestDist = dist;
      }
    }
    return best;
  }

  function onMapClick(event) {
    const id = nearestPin(event.clientX, event.clientY);
    if (!id || !isPending(id)) {
      closeHint();
      return;
    }
    showHint(id);
    // The click moved focus off the answer box (to the dot or the map); give it back so the host can go on
    // typing. Not after a tap, which would raise the on-screen keyboard over the map. preventScroll keeps the
    // single-column layout, where the box sits above the map, from jumping away from the dot. The keyboard
    // path (showHint from keydown) does not come through here, so a focused dot keeps its focus.
    const input = $('guessInput');
    if (event.pointerType !== 'touch' && !input.disabled) input.focus({ preventScroll: true });
  }

  /** Each click on a dot shows one more of its hints, up to all three. Hints are free. */
  function showHint(id) {
    if (!isPending(id)) return;
    const f = state.byId.get(id);
    const before = state.hintLevel.get(id) || 0;
    const level = Math.min(f.hints.length, before + 1);
    state.hintLevel.set(id, level);
    if (state.hintId && state.hintId !== id) nodes.get(state.hintId).dot.classed('selected', false);
    state.hintId = id;
    nodes.get(id).dot.classed('selected', true).classed('hinted', true);

    const list = $('hintList');
    list.textContent = '';
    f.hints.slice(0, level).forEach((text, i) => {
      const li = document.createElement('li');
      if (i === level - 1 && level > before) li.className = 'fresh';
      const key = document.createElement('span');
      key.className = 'k';
      key.textContent = `${i + 1}. ${HINT_LABELS[i] || '提示'}`;
      const value = document.createElement('span');
      value.className = i === 1 ? 'v mask' : 'v';
      value.textContent = text;
      li.append(key, value);
      list.append(li);
    });
    $('hintStep').textContent = `${level} / ${f.hints.length}`;
    $('hintFoot').textContent =
      `${level < f.hints.length ? '再點一次這個點，會多一段提示。' : '提示已經全部打開了。'}提示不扣分。`;
    $('hintCard').hidden = false;
    placeHintCard();
  }

  /** Keep the hint card next to its dot, above it if there is room and below it otherwise. */
  function placeHintCard() {
    if (!state.hintId) return;
    const n = nodes.get(state.hintId);
    const card = $('hintCard');
    const wrap = $('mapWrap').getBoundingClientRect();
    const dot = n.dot.node().getBoundingClientRect();
    const cx = dot.left + dot.width / 2 - wrap.left;
    const top = dot.top - wrap.top;
    const bottom = dot.bottom - wrap.top;
    // The dot was dragged out of view: the card has nothing to point at.
    if (cx < 0 || cx > wrap.width || bottom < 0 || top > wrap.height) {
      closeHint();
      return;
    }
    const gap = 12;
    const edge = 8;
    const w = card.offsetWidth;
    const h = card.offsetHeight;
    const x = Math.min(Math.max(cx - w / 2, edge), Math.max(edge, wrap.width - w - edge));
    let y = top - h - gap;
    const below = y < edge;
    if (below) y = bottom + gap;
    y = Math.min(y, Math.max(edge, wrap.height - h - edge));
    card.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
    card.style.setProperty('--arrow-x', `${Math.round(Math.min(Math.max(cx - x, 16), w - 16))}px`);
    card.classList.toggle('below', below);
  }

  function closeHint() {
    if (!state.hintId) return;
    nodes.get(state.hintId).dot.classed('selected', false);
    state.hintId = null;
    $('hintCard').hidden = true;
  }

  // ---------- panels ----------

  function renderCounts() {
    const total = state.regular.length;
    const found = state.foundRegular;
    const pct = total ? Math.round((found / total) * 1000) / 10 : 0;
    $('foundCount').textContent = String(found);
    $('totalCount').textContent = String(total);
    $('bonusCount').textContent = String(state.foundBonus);
    $('pctCount').textContent = `${pct}%`;
    $('meterFill').style.width = `${pct}%`;
    let ended = 0;
    for (const id of state.found.keys()) if (state.byId.get(id).status === 'ended') ended += 1;
    $('rackCount').textContent = `${state.found.size} 條`;
    $('rackSummary').textContent =
      `仍在辦 ${state.found.size - ended} 條，已停辦 ${ended} 條，其中 Bonus ${state.foundBonus} 條`;
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  /** Classes that colour a band: its genre, faded when ended, foil when Bonus. */
  function bandClasses(f) {
    return `band g-${f.genre}${f.status === 'ended' ? ' ended' : ''}${f.bonus ? ' bonus' : ''}`;
  }

  const BAND_PICTURE = '.band-img, .band-scrim, .band-foil';

  /**
   * Print the festival's image on a band: the picture, a scrim for the name and a foil layer (shown for Bonus).
   * Clears any picture left from an earlier use of the same band. A festival without an image, or whose image
   * fails to load, keeps the genre-coloured fabric. Only called for found festivals, so a hidden Bonus image is
   * never requested early.
   */
  function printBand(band, fabric, f) {
    fabric.querySelectorAll(BAND_PICTURE).forEach((node) => node.remove());
    band.classList.remove('img');
    if (!f.image) return;
    const img = el('img', 'band-img');
    img.alt = '';
    img.loading = 'lazy';
    img.decoding = 'async';
    img.style.objectPosition = f.image_pos || '';
    img.addEventListener('error', () => {
      if (!img.isConnected) return;
      console.error(`band image failed to load: ${f.id} ${f.image}`);
      band.classList.remove('img');
      fabric.querySelectorAll(BAND_PICTURE).forEach((node) => node.remove());
    });
    img.src = f.image;
    band.classList.add('img');
    fabric.prepend(img, el('span', 'band-scrim'), el('span', 'band-foil'));
  }

  /** Add the new festival's band on top of the rack. */
  function addBand(f, who) {
    const li = el('li', `${bandClasses(f)} latest`);
    li.title = `${f.name}，${f.city}，${statusText(f)}，${who} 找到`;
    const fabric = el('span', 'band-fabric');
    const meta = el('span', 'band-meta');
    if (f.bonus) meta.append(el('span', 'band-tag', 'BONUS'));
    meta.append(el('span', 'band-year', `首屆 ${f.first_year}`), el('span', 'band-who', who));
    if (f.status === 'ended') meta.append(el('span', 'band-stamp', `最後一屆 ${f.last_year}`));
    fabric.append(el('span', 'band-name', f.name), meta);
    printBand(li, fabric, f);
    const clasp = el('span', 'band-clasp');
    clasp.setAttribute('aria-hidden', 'true');
    li.append(fabric, clasp);
    const list = $('bands');
    const previous = list.querySelector('.band.latest');
    if (previous) previous.classList.remove('latest');
    list.prepend(li);
    $('rackEmpty').hidden = true;
  }

  function addFeed(entry) {
    state.feed.unshift(entry);
    state.feed.length = Math.min(state.feed.length, FEED_SIZE);
    const marks = {
      correct: (e) => (e.bonus ? `Bonus +${e.gained}` : `+${e.gained}`),
      already: () => '重複',
      wrong: () => '沒有',
    };
    $('feed').innerHTML = state.feed.map((e) =>
      `<li class="${e.status}${e.bonus ? ' bonus' : ''}"><span class="who">${escapeHtml(e.who)}</span>` +
      `<span class="what">${escapeHtml(e.what)}</span><span class="mark">${marks[e.status](e)}</span></li>`).join('');
    $('feedEmpty').hidden = true;
  }

  function renderRanking() {
    const top = [...state.scores].sort((a, b) => b[1] - a[1]).slice(0, RANK_SIZE);
    const best = top.length ? top[0][1] : 1;
    $('ranking').innerHTML = top.map(([who, n], i) =>
      `<li><span class="pos">${i + 1}</span><span class="who">${escapeHtml(who)}</span><span class="pts">${n} 分</span>` +
      `<span class="bar"><span style="width:${(n / best) * 100}%"></span></span></li>`).join('');
    $('rankingEmpty').hidden = top.length > 0;
  }

  let toastTimer = null;

  function showToast(rows, who, gained) {
    const toast = $('toast');
    const band = $('toastBand');
    const bonus = rows.some((f) => f.bonus);
    // Drop the classes first so a second Bonus in a row replays the sheen.
    band.className = 'band';
    void band.offsetWidth;
    const shown = rows.find((f) => f.bonus) || rows[0];
    band.className = bandClasses(shown);
    printBand(band, band.querySelector('.band-fabric'), shown);
    $('toastName').textContent = rows.map((f) => f.name).join('、');
    $('toastTag').hidden = !bonus;
    $('toastGain').textContent = `+${gained}`;
    $('toastWho').textContent = `${who} 答對${bonus ? '，Bonus 加倍計分' : ''}`;
    toast.classList.remove('show');
    void toast.offsetWidth; // restart the drop-in
    toast.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove('show'), TOAST_MS);
  }

  function setFeedback(text, kind) {
    const node = $('feedback');
    node.textContent = text;
    node.className = `feedback ${kind}`;
  }

  // ---------- game ----------

  function unlock(id, who) {
    const previous = state.latest;
    const f = state.byId.get(id);
    state.found.set(id, who);
    state.latest = id;
    if (f.bonus) state.foundBonus += 1;
    else state.foundRegular += 1;
    // Answered: this dot gives no more hints.
    if (state.hintId === id) closeHint();
    syncPin(id);
    const n = nodes.get(id);
    // Found dots go on top so dense areas like Taipei still show them.
    n.dot.raise();
    n.label.raise();
    addBand(f, who);
    if (previous) updateLabel(previous);
  }

  /** Try one answer; returns the result the Discord bot expects. */
  function guess(raw, by = '') {
    const text = String(raw).trim();
    const who = by || LOCAL_PLAYER;
    const prefix = by ? `${by}：` : '';
    // found and total count the regular festivals only; Bonus ones are extra.
    const result = (status, gained, message) => ({
      game: GAME, status, gained, message, found: state.foundRegular, total: state.regular.length,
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
      const message = `已經收過這條手環：${names}`;
      setFeedback(prefix + message, 'no');
      addFeed({ who, what: text, status: 'already' });
      return result('already', 0, message);
    }

    const rows = fresh.map((id) => state.byId.get(id));
    const gained = rows.reduce((sum, f) => sum + (f.bonus ? BONUS_POINTS : REGULAR_POINTS), 0);
    const bonus = rows.some((f) => f.bonus);
    fresh.forEach((id) => unlock(id, who));
    state.scores.set(who, (state.scores.get(who) || 0) + gained);
    updateScale();
    fresh.forEach(ripple);
    placeHintCard();
    renderCounts();
    renderRanking();
    const names = rows.map((f) => f.name).join('、');
    const message = bonus ? `答對 Bonus 題：${names}，得 ${gained} 分` : `答對：${names}，得 ${gained} 分`;
    setFeedback(prefix + message, bonus ? 'bonus' : 'ok');
    addFeed({ who, what: rows.map((f) => labelText(f.name)).join('、'), status: 'correct', gained, bonus });
    showToast(rows, who, gained);
    const out = result('correct', gained, message);
    if (state.foundRegular === state.regular.length) finish();
    return out;
  }

  function finish() {
    if (state.over) return;
    state.over = true;
    stopTimer();
    renderTimer();
    closeHint();
    // No dot offers hints once the paper is in.
    for (const id of nodes.keys()) syncPin(id);
    $('guessInput').disabled = true;
    $('guessButton').disabled = true;
    $('submitBtn').disabled = true;
    showReport();
  }

  /** Show every festival nobody found, Bonus ones included. */
  function reveal() {
    if (state.revealed) return;
    state.revealed = true;
    closeHint();
    for (const id of nodes.keys()) syncPin(id);
    updateScale();
    $('revealBtn').disabled = true;
    const missed = state.rows.filter((f) => !state.found.has(f.id));
    const regular = missed.filter((f) => !f.bonus).sort((a, b) => b.lat - a.lat);
    const bonus = missed.filter((f) => f.bonus).sort((a, b) => b.lat - a.lat);
    $('missed').innerHTML = [
      ...regular.map((f) => `<span title="${escapeHtml(f.city)}">${escapeHtml(f.name)}</span>`),
      ...bonus.map((f) => `<span class="bonus" title="${escapeHtml(f.city)}">${escapeHtml(f.name)}<b>BONUS</b></span>`),
    ].join('');
    $('missedCount').textContent = `${regular.length} 個，另有 Bonus ${bonus.length} 個`;
    $('missedSection').hidden = missed.length === 0;
  }

  function reportSummary() {
    const total = state.regular.length;
    const found = state.foundRegular;
    const pct = total ? Math.round((found / total) * 1000) / 10 : 0;
    return { total, found, pct, bonus: state.foundBonus, time: formatTime(state.stoppedAt) };
  }

  function showReport() {
    const r = reportSummary();
    const today = new Date().toLocaleDateString('zh-TW');
    $('rpMeta').textContent = `${today}，作答時間 ${r.time}，收集 ${r.found} / ${r.total} 條（${r.pct}%）`;
    $('rpBig').textContent = String(r.found);
    const row = (label, got, all, cls = '') =>
      `<tr class="${cls}"><td>${label}</td><td class="n">${got}</td><td class="n">${all}</td></tr>`;
    const count = (list) => list.filter((f) => state.found.has(f.id)).length;
    const active = state.regular.filter((f) => f.status === 'active');
    const ended = state.regular.filter((f) => f.status === 'ended');
    $('rpRows').innerHTML = row('仍在辦', count(active), active.length) +
      row('已停辦', count(ended), ended.length) +
      row('合計', r.found, r.total) +
      row('Bonus（另計）', r.bonus, '不計入', 'bonus');
    $('rpRank').textContent = RANKS.find(([min]) => r.pct >= min)[1];
    $('rpReveal').hidden = state.revealed || state.found.size === state.rows.length;
    $('copyNote').textContent = '';
    $('reportOverlay').classList.add('show');
    $('rpRestart').focus();
  }

  async function copyReport() {
    const r = reportSummary();
    const bonus = r.bonus ? `，另有 Bonus ${r.bonus} 條` : '';
    const text = `我在「全台音樂祭」收集了 ${r.found} / ${r.total} 條手環（${r.pct}%）${bonus}，作答時間 ${r.time}。`;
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
      if (event.key === 'Escape') {
        closeReport();
        closeHint();
      }
    });
    $('hintClose').onclick = closeHint;
    $('submitBtn').onclick = () => {
      if (confirm('確定交卷？交卷後就不能再作答了。')) finish();
    };
    $('revealBtn').onclick = () => {
      if (state.over || confirm('公布所有還沒找到的音樂祭（包含 Bonus 題）？成績會以目前的進度結算。')) {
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
    // Label overlaps and the hint card's spot are measured on screen, so redo them after a resize.
    window.addEventListener('resize', () => {
      if (!svg) return;
      declutterLabels();
      placeHintCard();
    });
  }

  // ---------- shell page interface ----------

  function setStatus(text, kind) {
    const node = $('discordStatus');
    node.textContent = text;
    node.className = `status ${kind || ''}`;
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

  function showLoadProblem(message, isError) {
    const status = $('mapStatus');
    status.classList.toggle('error', isError);
    status.textContent = message;
    // Inside the shell the header status belongs to the shell's connection, not to this page.
    if (!embedded) setStatus('未連線', 'off');
  }

  async function init() {
    bindUi();
    try {
      const [rows, topo] = await Promise.all([loadJson('festivals.json'), loadJson('counties-10t.json')]);
      if (!Array.isArray(rows) || !rows.some((f) => !f.bonus)) {
        const err = new Error('festivals.json has no regular festivals');
        console.error('[game] nothing to play', err);
        showLoadProblem('名單是空的，目前沒有可以作答的音樂祭。', false);
        rejectReady(err);
        return;
      }
      state.rows = rows;
      state.regular = rows.filter((f) => !f.bonus);
      for (const f of rows) {
        state.byId.set(f.id, f);
        for (const answer of f.answers) {
          const ids = state.aliasMap.get(answer) || [];
          ids.push(f.id);
          state.aliasMap.set(answer, ids);
        }
      }
      drawMap(topo);
      renderCounts();
      $('mapStatus').remove();
      for (const id of ['guessInput', 'guessButton', 'revealBtn', 'submitBtn']) $(id).disabled = false;
      if (state.active) $('guessInput').focus();
      resolveReady();
    } catch (err) {
      console.error('[game] failed to load', err);
      showLoadProblem(`載入失敗：${err.message}。請確認 bot 正在執行，並透過 http://127.0.0.1:8766/ 開啟這個頁面。`, true);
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
