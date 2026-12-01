(() => {
  'use strict';

  // Key the Discord bot uses to keep this game's scores apart from the others.
  const GAME = 'livehouses';
  const POINTS = 1;
  // What each of the three hints in livehouses.json says, in the order they are shown.
  const HINT_LABELS = ['類型與地區', '第一個字與字數', '地址'];
  // Map shape of each category (unit size, scaled by the dot radius) and how far it reaches from its centre.
  const CATEGORIES = [
    { key: 'livehouse', label: 'Live house', path: 'M1,0A1,1 0 1,1 -1,0A1,1 0 1,1 1,0Z', reach: 1 },
    { key: 'large_venue', label: '大型場館', path: 'M0,-1.3L1.3,0L0,1.3L-1.3,0Z', reach: 1.3 },
    { key: 'arena', label: '巨蛋體育館', path: 'M-0.92,-0.92H0.92V0.92H-0.92Z', reach: 1.1 },
    { key: 'bar', label: '酒吧咖啡廳', path: 'M0,-1.25L1.2,0.9H-1.2Z', reach: 1.2 },
  ];
  const CATEGORY = new Map(CATEGORIES.map((c) => [c.key, c]));
  const REGIONS = [
    { key: 'all', label: '全台', counties: null },
    { key: 'taipei-city', label: '臺北市', counties: ['臺北市'] },
    { key: 'taipei', label: '雙北', counties: ['臺北市', '新北市'] },
    { key: 'north', label: '北部', counties: ['基隆市', '臺北市', '新北市', '桃園市', '新竹市', '新竹縣', '宜蘭縣'] },
    { key: 'central', label: '中部', counties: ['苗栗縣', '臺中市', '彰化縣', '南投縣', '雲林縣'] },
    { key: 'south', label: '南部', counties: ['嘉義市', '嘉義縣', '臺南市', '高雄市', '屏東縣', '澎湖縣'] },
    { key: 'east', label: '東部', counties: ['花蓮縣', '臺東縣'] },
  ];
  // Kinmen is drawn in its own box so the main island can stay large.
  const INSET_COUNTY = '金門縣';
  // Matsu has no venue on the list, so it is left off the map.
  const HIDDEN_COUNTIES = new Set(['連江縣']);
  const VIEW = { width: 800, height: 900 };
  const MAX_ZOOM = 24;
  const LABEL_ZOOM = 2.2;
  // Longer names get a shorter map label; the ticket and the tooltip show the full name.
  const LABEL_MAX = 12;
  const LABEL_LATIN_MAX = 16;
  const FEED_SIZE = 6;
  const RANK_SIZE = 5;
  const TOAST_MS = 2600;
  const LOCAL_PLAYER = '本機';
  // Dot radii in map units at zoom 1. A dot's size shrinks with zoom^0.9, so on screen it stays about 5 to 6 px.
  const PENDING_R = 4.6;
  const FOUND_R = 5.8;
  const SIZE_EXPONENT = 0.9;
  // Venues closer than this (map units, roughly 340 m) would still overlap at full zoom, so they are drawn on a
  // small ring around their shared spot. Taipei has 58 venues: with this value the biggest group is 6, and two
  // venues of different groups are at least 0.73 units apart at their true spots. The ring moves dots away from
  // their true spots, so a few dots of neighbouring groups can still end up closer than that (the closest pair
  // is about 0.47 units at 24x); they overlap a little but each is still clickable, the nearest one wins.
  const CLUSTER_UNITS = 0.7;
  // A click within this many screen pixels of a dot counts as a click on it.
  const CLICK_SLOP = 14;
  const RANKS = [
    [100, '全破，場場都有你的票根'],
    [80, '後台通行證常客'],
    [60, '場內固定班底'],
    [40, '偶爾搶早鳥票'],
    [20, '只進過一兩場'],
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
    rows: [],
    byId: new Map(),
    labels: new Map(), // id -> short name for the map and the feed, different for every venue
    answerMap: new Map(), // normalized answer -> id
    brands: new Map(), // normalized brand -> example text such as "LegacyMAX"
    found: new Map(), // id -> player who found it, in the order found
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
    hintId: null, // venue whose hint card is open
  };
  const nodes = new Map(); // id -> { dot, label, inset, ax, ay, x, y, r, reach, scale, fontSize, cluster }

  const TRAILING_SYMBOLS = /[\s&+\-,.:;/|·、，]+$/u;

  /** A map label short enough to read; preferHan lets a long mixed name keep only its Chinese part. */
  function labelText(name, preferHan = true) {
    if (name.length <= LABEL_MAX) return name;
    const words = name.split(/\s+/);
    if (words.length > 1) {
      // "必應創造展演空間 B'IN LIVE SPACE": the Chinese part alone is the label, if it says enough.
      const han = words.filter((part) => /\p{Script=Han}/u.test(part)).join('');
      if (preferHan && han.length >= 2 && han.length <= LABEL_MAX) return han;
      let out = '';
      for (const word of words) {
        const next = out ? `${out} ${word}` : word;
        if (next.length > LABEL_LATIN_MAX) break;
        out = next;
      }
      if (out === name) return name;
      out = out.replace(TRAILING_SYMBOLS, '');
      if (out) return `${out}…`;
    }
    return `${name.slice(0, LABEL_MAX).replace(TRAILING_SYMBOLS, '')}…`;
  }

  // A dot that still offers hints.
  const isPending = (id) => !state.found.has(id) && !state.revealed && !state.over;
  const serialOf = (n) => String(n).padStart(3, '0');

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
    if (!inset) throw new Error(`county ${INSET_COUNTY} is missing from counties-10t.json`);

    mainProj = d3.geoMercator().fitExtent([[20, 20], [VIEW.width - 20, VIEW.height - 20]],
      { type: 'FeatureCollection', features: main });
    // Top left of the map is open sea north of Penghu, so the box covers no part of the main island.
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

    // Labels go below the dots so a label's halo can never hide a venue.
    const layers = {
      main: { labels: zoomable.append('g'), dots: zoomable.append('g') },
      inset: { labels: insetLayer.append('g'), dots: insetLayer.append('g') },
    };
    for (const f of state.rows) {
      const isInset = f.city === INSET_COUNTY;
      const [x, y] = (isInset ? insetProj : mainProj)([f.lon, f.lat]);
      const layer = isInset ? layers.inset : layers.main;
      const dot = layer.dots.append('path')
        .attr('class', `dot cat-${f.category}`)
        .attr('d', CATEGORY.get(f.category).path)
        .attr('data-id', f.id)
        .on('mouseenter', (event) => showTip(event, f.id))
        .on('mousemove', (event) => moveTip(event))
        .on('mouseleave', hideTip)
        .on('keydown', (event) => {
          if (event.key !== 'Enter' && event.key !== ' ') return;
          event.preventDefault();
          showHint(f.id);
        });
      const label = layer.labels.append('text').attr('class', 'label').text(state.labels.get(f.id));
      nodes.set(f.id, { dot, label, inset: isInset, ax: x, ay: y, x, y });
      syncPin(f.id);
    }
    assignClusters();

    zoomBehavior = d3.zoom()
      .scaleExtent([1, MAX_ZOOM])
      // Some slack around the island so Taipei, at the top edge, can be dragged to the middle.
      .translateExtent([[-250, -250], [VIEW.width + 250, VIEW.height + 250]])
      // A press that wobbles a few pixels is still a click on a dot, not a drag.
      .clickDistance(5)
      .on('zoom', (event) => {
        zoomable.attr('transform', event.transform);
        state.zoomK = event.transform.k;
        // The Kinmen box only makes sense in the whole-island view; zoomed in or dragged away it would hide venues.
        const { k, x, y } = event.transform;
        setInsetAway(k > 1.15 || Math.hypot(x, y) > 30);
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

  /** Fade the Kinmen box in or out; its dots leave the tab order while it is hidden. */
  function setInsetAway(away) {
    if (insetLayer.classed('away') === away) return;
    insetLayer.classed('away', away);
    for (const [id, n] of nodes) if (n.inset) syncPin(id);
    declutterLabels();
  }

  /** Group venues that sit on (almost) the same spot, so they can be spread on a ring. */
  function assignClusters() {
    const ids = [...nodes.keys()];
    const parent = new Map(ids.map((id) => [id, id]));
    const find = (id) => (parent.get(id) === id ? id : find(parent.get(id)));
    for (let i = 0; i < ids.length; i += 1) {
      for (let j = i + 1; j < ids.length; j += 1) {
        const a = nodes.get(ids[i]);
        const b = nodes.get(ids[j]);
        if (a.inset === b.inset && Math.hypot(a.ax - b.ax, a.ay - b.ay) < CLUSTER_UNITS) {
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

  /** Put the members of a cluster on a ring wide enough that their dots do not touch. */
  function placeCluster(cluster) {
    const { members } = cluster;
    if (members.length < 2) return;
    const scale = nodes.get(members[0]).scale;
    const gap = (2.1 * FOUND_R) / Math.pow(scale, SIZE_EXPONENT);
    const radius = gap / (2 * Math.sin(Math.PI / members.length));
    members.forEach((id, i) => {
      const angle = -Math.PI / 2 + (2 * Math.PI * i) / members.length;
      const n = nodes.get(id);
      n.x = cluster.cx + radius * Math.cos(angle);
      n.y = cluster.cy + radius * Math.sin(angle);
    });
  }

  function updateScale() {
    for (const [id, n] of nodes) {
      const scale = n.inset ? 1 : state.zoomK;
      n.scale = scale;
      n.r = (state.found.has(id) ? FOUND_R : PENDING_R) / Math.pow(scale, SIZE_EXPONENT);
      n.reach = n.r * CATEGORY.get(state.byId.get(id).category).reach;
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
   * Give each label that should show the first spot around its dot that does not overlap a
   * label already placed or another venue's dot; newest finds go first and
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
      const rest = [...nodes.keys()].filter((id) => !state.found.has(id));
      const insetAway = insetLayer.classed('away');
      const placed = [];
      for (const id of [...newestFirst, ...rest]) {
        const n = nodes.get(id);
        const el = n.label.node();
        el.classList.remove('crowded');
        if (!el.classList.contains('show') || (n.inset && insetAway)) continue;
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

  /** Bring a dot's classes and keyboard access in line with the game state. */
  function syncPin(id) {
    const n = nodes.get(id);
    const f = state.byId.get(id);
    const found = state.found.has(id);
    const pending = isPending(id);
    n.dot
      .classed('found', found)
      .classed('revealed', state.revealed && !found)
      .classed('pending', pending)
      .attr('tabindex', pending ? (n.inset && insetLayer.classed('away') ? -1 : 0) : null)
      .attr('role', pending ? 'button' : null)
      .attr('aria-label', pending ? `${f.city}的待答場地，按 Enter 看提示` : null);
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
    const pts = region.counties
      ? state.rows.filter((f) => region.counties.includes(f.city)).map((f) => mainProj([f.lon, f.lat]))
      : [];
    if (pts.length) {
      const [x0, x1] = d3.extent(pts, (p) => p[0]);
      const [y0, y1] = d3.extent(pts, (p) => p[1]);
      const pad = 60;
      const k = Math.min(MAX_ZOOM, Math.max(1, Math.min(VIEW.width / (x1 - x0 + pad), VIEW.height / (y1 - y0 + pad))));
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
    const f = state.byId.get(id);
    const who = found ? `${state.found.get(id)} 找到` : '沒有人找到';
    const parts = [f.category_label, `${f.city}${f.district}`, who];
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

  /** The pending dot closest to a screen point, if the point is close enough to it. */
  function nearestPin(x, y) {
    const insetAway = insetLayer.classed('away');
    let best = null;
    let bestDist = Infinity;
    for (const [id, n] of nodes) {
      // Only dots that still give hints: in a crowded area a found dot must not hide a pending one next to it.
      if (!isPending(id) || (n.inset && insetAway)) continue;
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
    if (!id) {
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
    if (!isPending(id) || (nodes.get(id).inset && insetLayer.classed('away'))) return;
    const f = state.byId.get(id);
    const before = state.hintLevel.get(id) || 0;
    const level = Math.min(f.hints.length, before + 1);
    state.hintLevel.set(id, level);
    if (state.hintId && state.hintId !== id) nodes.get(state.hintId).dot.classed('selected', false);
    state.hintId = id;
    nodes.get(id).dot.classed('selected', true).classed('hinted', true);
    $('hintCard').className = `hint-card cat-${f.category}`;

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
    // The dot was dragged out of view (or its Kinmen box faded out): the card has nothing to point at.
    if (cx < 0 || cx > wrap.width || bottom < 0 || top > wrap.height || (n.inset && insetLayer.classed('away'))) {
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

  function el(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  /** The small shape + name that marks a category in the legend and the folder summary. */
  function categoryKey(c) {
    const key = el('i', `key shape-${c.key}`);
    key.setAttribute('aria-hidden', 'true');
    return key;
  }

  function renderLegend() {
    const legend = $('legend');
    for (const c of CATEGORIES) {
      const li = el('li', `cat-${c.key}`);
      li.append(categoryKey(c), c.label);
      legend.append(li);
    }
    legend.append(el('li', 'note', '空心待答，實心已找到'));
  }

  function renderCounts() {
    const total = state.rows.length;
    const found = state.found.size;
    const pct = total ? Math.round((found / total) * 1000) / 10 : 0;
    $('foundCount').textContent = String(found);
    $('totalCount').textContent = String(total);
    $('pctCount').textContent = `${pct}%`;
    $('meterFill').style.width = `${pct}%`;
    $('rackCount').textContent = `${found} 張`;
    const summary = $('rackSummary');
    summary.textContent = '';
    for (const c of CATEGORIES) {
      const got = [...state.found.keys()].filter((id) => state.byId.get(id).category === c.key).length;
      const li = el('li', `cat-${c.key}`);
      li.append(categoryKey(c), c.label, el('b', '', String(got)));
      summary.append(li);
    }
  }

  /**
   * One printed ticket: colour band by category, the venue on the left, a serial stub on the right
   * behind a perforated tear line. Used in the folder and in the toast.
   */
  function buildTicket(f, who, serial, extraClass = '', tag = 'li') {
    const li = el(tag, `ticket cat-${f.category} ${extraClass}`.trim());
    li.title = `${f.name}，${f.category_label}，${f.city}${f.district}，${who} 找到，第 ${serial} 張`;
    const paper = el('div', 'paper');
    const main = el('div', 't-main');
    const cat = el('span', 't-cat');
    cat.append(el('i', `shape-${f.category}`), f.category_label);
    main.append(cat, el('span', 't-name', f.name), el('span', 't-where', `${f.city}${f.district}`), el('span', 't-who', `${who} 找到`));
    const stub = el('div', 'stub');
    stub.append(el('span', 'no', 'NO.'), el('b', 'num', serialOf(serial)), el('span', 'bars'));
    paper.append(el('span', 't-band'), main, stub);
    li.append(paper);
    return li;
  }

  /** Add the new venue's ticket on top of the folder. */
  function addTicket(f, who, serial) {
    const list = $('tickets');
    const previous = list.querySelector('.ticket.latest');
    if (previous) previous.classList.remove('latest');
    list.prepend(buildTicket(f, who, serial, 'latest'));
    $('rackEmpty').hidden = true;
  }

  function addFeed(entry) {
    state.feed.unshift(entry);
    state.feed.length = Math.min(state.feed.length, FEED_SIZE);
    const marks = {
      correct: (e) => `+${e.gained}`,
      already: () => '重複',
      wrong: (e) => e.mark || '沒有',
    };
    $('feed').innerHTML = state.feed.map((e) =>
      `<li class="${e.status}"><span class="who">${escapeHtml(e.who)}</span>` +
      `<span class="what">${escapeHtml(e.what)}</span><span class="mark">${escapeHtml(marks[e.status](e))}</span></li>`).join('');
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

  function showToast(f, who, serial) {
    const toast = $('toast');
    const ticket = buildTicket(f, who, serial, '', 'div');
    ticket.removeAttribute('title');
    $('toastSlot').replaceChildren(ticket);
    $('toastWho').textContent = `${who} 答對，+${POINTS}`;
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
    // Answered: this dot gives no more hints.
    if (state.hintId === id) closeHint();
    syncPin(id);
    const n = nodes.get(id);
    // Found dots go on top so dense areas like Taipei still show them.
    n.dot.raise();
    n.label.raise();
    addTicket(f, who, state.found.size);
    if (previous) updateLabel(previous);
  }

  /** Try one answer; returns the result the Discord bot expects. */
  function guess(raw, by = '') {
    const text = String(raw).trim();
    const who = by || LOCAL_PLAYER;
    const prefix = by ? `${by}：` : '';
    const result = (status, gained, message) => ({
      game: GAME, status, gained, message, found: state.found.size, total: state.rows.length,
    });
    if (!text) return result('wrong', 0, '');
    if (state.over) return result('wrong', 0, '已經交卷了');
    startTimer();

    const key = norm(text);
    const id = state.answerMap.get(key);
    if (!id) {
      // A chain's name alone is not an answer: say which branch to type instead.
      if (state.brands.has(key)) {
        const message = `請打分店名，例如 ${state.brands.get(key)}`;
        setFeedback(prefix + message, 'no');
        addFeed({ who, what: text, status: 'wrong', mark: '要分店名' });
        return result('wrong', 0, message);
      }
      const message = `「${text}」不在名單上`;
      setFeedback(prefix + message, 'no');
      addFeed({ who, what: text, status: 'wrong' });
      return result('wrong', 0, message);
    }
    const f = state.byId.get(id);
    if (state.found.has(id)) {
      const message = `已經收過這張票根：${f.name}`;
      setFeedback(prefix + message, 'no');
      addFeed({ who, what: text, status: 'already' });
      return result('already', 0, message);
    }

    unlock(id, who);
    state.scores.set(who, (state.scores.get(who) || 0) + POINTS);
    updateScale();
    ripple(id);
    placeHintCard();
    renderCounts();
    renderRanking();
    const message = `答對：${f.name}，得 ${POINTS} 分`;
    setFeedback(prefix + message, 'ok');
    addFeed({ who, what: state.labels.get(f.id), status: 'correct', gained: POINTS });
    showToast(f, who, state.found.size);
    const out = result('correct', POINTS, message);
    if (state.found.size === state.rows.length) finish();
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

  /** Show every venue nobody found. */
  function reveal() {
    if (state.revealed) return;
    state.revealed = true;
    closeHint();
    for (const id of nodes.keys()) syncPin(id);
    updateScale();
    $('revealBtn').disabled = true;
    const missed = state.rows.filter((f) => !state.found.has(f.id)).sort((a, b) => b.lat - a.lat);
    $('missed').innerHTML = missed.map((f) =>
      `<span class="cat-${f.category}" title="${escapeHtml(`${f.city}${f.district}`)}">${escapeHtml(f.name)}</span>`).join('');
    $('missedCount').textContent = `${missed.length} 間`;
    $('missedSection').hidden = missed.length === 0;
  }

  function reportSummary() {
    const total = state.rows.length;
    const found = state.found.size;
    const pct = total ? Math.round((found / total) * 1000) / 10 : 0;
    return { total, found, pct, time: formatTime(state.stoppedAt) };
  }

  function showReport() {
    const r = reportSummary();
    const today = new Date().toLocaleDateString('zh-TW');
    $('rpMeta').textContent = `${today}，作答時間 ${r.time}，收集 ${r.found} / ${r.total} 張（${r.pct}%）`;
    $('rpBig').textContent = String(r.found);
    $('rpPct').textContent = `${Math.round(r.pct)}%`;
    const row = (label, got, all) => `<tr><td>${label}</td><td class="n">${got}</td><td class="n">${all}</td></tr>`;
    $('rpRows').innerHTML = CATEGORIES.map((c) => {
      const list = state.rows.filter((f) => f.category === c.key);
      return row(c.label, list.filter((f) => state.found.has(f.id)).length, list.length);
    }).join('') + row('合計', r.found, r.total);
    $('rpRank').textContent = RANKS.find(([min]) => r.pct >= min)[1];
    $('rpReveal').hidden = state.revealed || r.found === r.total;
    $('copyNote').textContent = '';
    $('reportOverlay').classList.add('show');
    $('rpRestart').focus();
  }

  async function copyReport() {
    const r = reportSummary();
    const text = `我在「全台 live house」收集了 ${r.found} / ${r.total} 張票根（${r.pct}%），作答時間 ${r.time}。`;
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
      if (state.over || confirm('公布所有還沒找到的場地？成績會以目前的進度結算。')) {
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

  function indexVenues(venues, brands) {
    state.rows = venues;
    for (const f of venues) {
      if (!CATEGORY.has(f.category)) throw new Error(`${f.id}: unknown category ${f.category}`);
      state.byId.set(f.id, f);
      for (const answer of f.answers) {
        if (state.answerMap.has(answer) && state.answerMap.get(answer) !== f.id) {
          console.error(`[game] answer "${answer}" belongs to both ${state.answerMap.get(answer)} and ${f.id}`);
          continue;
        }
        state.answerMap.set(answer, f.id);
      }
    }
    // Two names can shorten to the same label (two 後台 venues): those keep a longer form, then the full name.
    const forms = [(f) => labelText(f.name), (f) => labelText(f.name, false), (f) => f.name];
    let pending = venues;
    for (const form of forms) {
      const count = new Map();
      for (const f of pending) count.set(form(f), (count.get(form(f)) || 0) + 1);
      for (const f of pending) state.labels.set(f.id, form(f));
      pending = pending.filter((f) => count.get(form(f)) > 1);
      if (!pending.length) break;
    }
    for (const [brand, example] of Object.entries(brands || {})) state.brands.set(brand, example);
    const first = [...state.brands.values()][0];
    if (first) {
      $('brandExample').textContent = `，例如 ${first}`;
      $('brandExample').hidden = false;
    }
  }

  async function init() {
    bindUi();
    try {
      const [data, topo] = await Promise.all([loadJson('livehouses.json'), loadJson('counties-10t.json')]);
      if (!data || !Array.isArray(data.venues) || !data.venues.length) {
        const err = new Error('livehouses.json has no venues');
        console.error('[game] nothing to play', err);
        showLoadProblem('名單是空的，目前沒有可以作答的場地。', false);
        rejectReady(err);
        return;
      }
      indexVenues(data.venues, data.brands);
      renderLegend();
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
