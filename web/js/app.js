import { api, MOCK } from './api.js';
import { renderItem, renderStrip, srcLabel, renderDetail, renderComments } from './render.js';
import { CONFIG } from './config.js';
import { preload } from './preload.js';
import { Shorts } from './shorts.js';
import { SettingsPage } from './settings.js';
import { esc, ago, hhmm, store, radarSvg } from './util.js';

const TABS = [
  { id: 'mixed', label: 'MIX', ch: '01', title: 'MIXED SIGNAL' },
  { id: 'shorts', label: 'SHORTS', ch: '02', title: 'SHORT-FORM INTERCEPTS' },
  { id: 'personal', label: 'PEOPLE', ch: '03', title: 'PERSONAL // FRIENDS + FAMILY' },
  { id: 'news', label: 'NEWS', ch: '04', title: 'NEWS // WORLD + NATIONAL' },
  { id: 'sports', label: 'SPORTS', ch: '05', title: 'SPORTS // SCORES + STORIES' },
  { id: 'tech', label: 'TECH', ch: '06', title: 'TECH // ML + ENGINEERING' },
];

const $ = (s) => document.querySelector(s);
const feedEl = $('#feed');
const shortsEl = $('#shorts');
const root = document.documentElement;

/* ---------------- settings ---------------- */
const settings = {
  theme: store.get('theme', 'green'),
  fx: store.get('fx', 'on'),
  phosphor: store.get('phosphor', 'on'),
};
function applySettings() {
  Object.assign(root.dataset, settings);
  document.querySelector('meta[name="theme-color"]').content = settings.theme === 'amber' ? '#070402' : '#030603';
  document.querySelectorAll('.seg[data-set]').forEach((seg) => {
    seg.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', String(settings[seg.dataset.set] === b.dataset.v)));
  });
}
applySettings();

/* ---------------- toast ---------------- */
let toastTimer;
function toast(msg, undo) {
  const t = $('#toast');
  t.innerHTML = `<span>${esc(msg)}</span>${undo ? '<button>UNDO</button>' : ''}`;
  if (undo) t.querySelector('button').onclick = () => { undo(); t.classList.remove('show'); };
  t.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), undo ? 5000 : 2400);
}

/* ---------------- seen tracking ---------------- */
const seenSent = new Set();
const seenQueue = new Set();
const seenTimers = new Map();
function markSeen(id) {
  if (!id || seenSent.has(id)) return;
  seenSent.add(id);
  seenQueue.add(id);
}
const seenObs = new IntersectionObserver((entries) => {
  for (const e of entries) {
    const id = e.target.dataset.id;
    const visible = e.intersectionRatio >= 0.5 || e.intersectionRect.height >= innerHeight * 0.5;
    if (visible && !seenSent.has(id) && !seenTimers.has(id)) {
      seenTimers.set(id, setTimeout(() => { seenTimers.delete(id); markSeen(id); e.target.classList.add('seen'); }, 1200));
    } else if (!visible && seenTimers.has(id)) {
      clearTimeout(seenTimers.get(id));
      seenTimers.delete(id);
    }
  }
}, { threshold: [0, 0.25, 0.5] });
function flushSeen() {
  if (!seenQueue.size) return;
  const ids = [...seenQueue];
  seenQueue.clear();
  api.seen(ids).catch(() => ids.forEach((i) => seenQueue.add(i)));
}
setInterval(flushSeen, 5000);
document.addEventListener('visibilitychange', () => document.visibilityState === 'hidden' && flushSeen());

/* ---------------- feedback ---------------- */
// What you've acted on, so a card keeps its state when a source button or tab redraws the list.
const marks = { kept: new Set(), dropped: new Set(), muted: new Set() };
function handleAction(kind, card, btn) {
  const id = card.dataset.id;
  if (kind === 'up') {
    const on = btn.getAttribute('aria-pressed') !== 'true';
    btn.setAttribute('aria-pressed', String(on));
    marks.kept[on ? 'add' : 'delete'](id);
    api.feedback(id, on ? 'up' : 'unup').catch(() => toast('FEEDBACK NOT SAVED'));
    if (on) toast('SIGNAL KEPT · RANKING UPDATED');
  } else if (kind === 'down') {
    api.feedback(id, 'down').catch(() => toast('FEEDBACK NOT SAVED'));
    if (card.classList.contains('short')) { toast('SHORT DROPPED'); return; }
    marks.dropped.add(id);
    const saved = card.innerHTML;
    card.innerHTML = '<div class="dropped"><span>SIGNAL DISCARDED</span><button data-undo>UNDO</button></div>';
    card.querySelector('[data-undo]').onclick = () => {
      card.innerHTML = saved;
      marks.dropped.delete(id);
      api.feedback(id, 'undo').catch(() => {});
    };
  } else if (kind === 'more') {
    api.feedback(id, 'more').catch(() => toast('FEEDBACK NOT SAVED'));
    toast('TUNING: MORE LIKE THIS');
  } else if (kind === 'mute') {
    const handle = card.dataset.author;
    const cards = [...document.querySelectorAll('[data-author]')].filter((c) => c.dataset.author === handle);
    cards.forEach((c) => { c.hidden = true; });
    marks.muted.add(handle);
    api.feedback(id, 'mute', { author: handle }).catch(() => toast('FEEDBACK NOT SAVED'));
    toast(`MUTED ${handle}`, () => {
      cards.forEach((c) => { c.hidden = false; });
      marks.muted.delete(handle);
      api.feedback(id, 'unmute', { author: handle }).catch(() => {});
    });
  } else if (kind === 'open') {
    api.feedback(id, 'open').catch(() => {});
  }
}

/* ---------------- shorts ---------------- */
const shorts = new Shorts(shortsEl, { api, toast, onAction: handleAction });
shorts.onSeen = markSeen;

/* ---------------- tabs + feeds ---------------- */
const states = {};
let state = null;
let pendingShortFocus = null;

$('#tabs').innerHTML = TABS.map((t) =>
  `<button role="tab" data-tab="${t.id}" aria-selected="false" aria-label="${t.title}"><span class="n">${t.ch}</span><span class="l">${t.label}</span></button>`).join('');
$('#tabs').addEventListener('click', (e) => {
  const b = e.target.closest('[data-tab]');
  if (b) go(b.dataset.tab);
});

// Hash routes: #<tab>, #<tab>/item/<id> (detail over that tab), #<tab>/settings (settings over that tab).
const parseHash = () => {
  const [t, kind, id] = location.hash.slice(1).split('/');
  return { tab: TABS.some((x) => x.id === t) ? t : 'mixed', item: kind === 'item' && id ? decodeURIComponent(id) : null,
           settings: kind === 'settings' };
};
const currentTab = () => parseHash().tab;
let shownTab = null;
function route() {
  const { tab, item, settings: wantSettings } = parseHash();
  if (tab !== shownTab) show(tab);
  if (item) openDetail(item);
  else closeDetail();
  if (wantSettings) openSettings();
  else closeSettings();
}
let pushedOverlay = false;
/** Back from details or settings: use history when we pushed the overlay, else go to the tab. */
function closeOverlay() {
  if ((pushedOverlay || pushedDetail) && history.length > 1) history.back();
  else location.hash = currentTab();
  pushedOverlay = false;
}
function go(tab) {
  if (currentTab() === tab && !parseHash().item && !parseHash().settings) {
    if (tab === 'shorts') shortsEl.scrollTo({ top: 0, behavior: 'smooth' });
    else window.scrollTo({ top: 0, behavior: 'smooth' });
  } else {
    location.hash = tab;
  }
}
window.addEventListener('hashchange', route);

function show(tab) {
  shownTab = tab;
  const meta = TABS.find((t) => t.id === tab);
  document.querySelectorAll('#tabs [data-tab]').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.tab === tab)));
  document.body.dataset.tab = tab;
  $('#tabTitle').textContent = `CH ${meta.ch} :: ${meta.title}`;
  document.title = `Relay · ${meta.label}`;

  if (state) state.scroll = window.scrollY;

  if (tab === 'shorts') {
    feedEl.hidden = true;
    shortsEl.hidden = false;
    state = null;
    shorts.activate(pendingShortFocus);
    pendingShortFocus = null;
    return;
  }
  shorts.deactivate();
  shortsEl.hidden = true;
  feedEl.hidden = false;

  const s = states[tab] || (states[tab] = newState(tab));
  state = s;
  renderShell(s);
  if (s.ready) {
    drawList(s);
    requestAnimationFrame(() => window.scrollTo(0, s.scroll));
  } else {
    window.scrollTo(0, 0);
    firstLoad(s).then(prefetchTabs);
  }
}

/** A tab holds one list per source, plus 'all'. Each has its own items and cursor. */
const newList = (items = [], cursor = null) => ({ items, cursor, done: !cursor, loading: false, error: false });
const newState = (tab) => ({
  tab, meta: TABS.find((t) => t.id === tab), lists: { all: newList() }, sources: [], filter: 'all',
  ready: false, loading: null, error: false, progress: '', scroll: 0,
});
const listOf = (s) => s.lists[s.filter] || s.lists.all;

// The first load gets the top posts and the top few of every source in one request, then waits for the photos
// you'd see first, so the page appears complete. Photos further down follow in ranking order.
const FIRST_PHOTOS_MAX_MS = 10000;
function firstLoad(s) {
  if (!s.loading) s.loading = loadTab(s).finally(() => { s.loading = null; });
  return s.loading;
}
async function loadTab(s) {
  s.error = false;
  s.progress = '';
  if (state === s) renderEnd(s);
  try {
    const r = await api.feed(s.tab, null, { limit: CONFIG.firstPage, heads: CONFIG.heads });
    const heads = r.sources || [];
    await preload([...r.items.slice(0, 12), ...heads.flatMap((h) => h.items.slice(0, 2))], {
      maxMs: FIRST_PHOTOS_MAX_MS,
      onProgress: (n, total) => { s.progress = total ? `${n}/${total}` : ''; if (state === s) renderEnd(s); },
    });
    s.lists = { all: newList(r.items, r.next_cursor) };
    for (const h of heads) s.lists[h.source] = newList(h.items, h.next_cursor);
    s.sources = heads.map((h) => h.source);
    if (!s.lists[s.filter]) s.filter = 'all';
    s.ready = true;
    preload([...r.items, ...heads.flatMap((h) => h.items)]);
  } catch {
    s.error = true;
  }
  if (state === s) { if (s.ready) drawList(s); else renderEnd(s); }
}

/** Once the tab you're on is up, get the other tabs ready too, one at a time. */
let prefetching = false;
async function prefetchTabs() {
  if (prefetching || !state?.ready) return;
  prefetching = true;
  try {
    for (const t of TABS) {
      if (t.id === 'shorts') continue;
      const s = states[t.id] || (states[t.id] = newState(t.id));
      if (!s.ready) await firstLoad(s);
    }
  } finally { prefetching = false; }
}

function drawList(s) {
  $('#list').innerHTML = '';
  appendItems(s, listOf(s).items);
  renderEnd(s);
  // A fresh observer reports whether the end is already on screen.
  sentinelObs.disconnect();
  sentinelObs.observe($('#sentinel'));
}

function renderShell(s) {
  feedEl.innerHTML = `
    <div class="feed-head">
      <div class="ch">&gt; CHANNEL ${s.meta.ch} :: ${esc(s.meta.title)}</div>
      <div class="ch-sub"><span id="count">0</span> SIGNALS · RANKED BY PRIORITY</div>
      ${MOCK ? '<div class="sim-note">SIMULATION MODE · MOCK DATA · NO BACKEND CONNECTED</div>' : ''}
      <div class="chips" id="chips" role="toolbar" aria-label="Filter by source"></div>
    </div>
    <div id="list"></div>
    <div id="sentinel" aria-hidden="true"></div>
    <div id="end"></div>`;
  sentinelObs.disconnect();
}

function appendItems(s, items) {
  const list = $('#list');
  // Shorts inside a text feed collapse into one horizontal strip at the first short's position.
  items = items.filter((i) => !marks.dropped.has(i.id) && !marks.muted.has(i.author?.handle));
  const shortItems = items.filter((i) => i.kind === 'short');
  let html = '';
  let stripDone = false;
  for (const it of items) {
    if (it.kind === 'short') {
      if (!stripDone) { html += renderStrip(shortItems); stripDone = true; }
      continue;
    }
    html += renderItem(it);
  }
  list.insertAdjacentHTML('beforeend', html);
  list.querySelectorAll('.card:not([data-obs])').forEach((c) => {
    c.dataset.obs = '1';
    seenObs.observe(c);
    if (marks.kept.has(c.dataset.id)) c.querySelector('[data-act="up"]')?.setAttribute('aria-pressed', 'true');
    const t = c.querySelector('.text.clamp');
    if (t && t.scrollHeight > t.clientHeight + 4) t.insertAdjacentHTML('afterend', '<button class="expand">EXPAND ▾</button>');
  });
  const held = listOf(s).items;
  $('#count').textContent = held.filter((i) => i.kind !== 'short').length + (held.some((i) => i.kind === 'short') ? 1 : 0);
  renderChips(s);
}

function renderChips(s) {
  const { sources } = s;
  const el = $('#chips');
  if (sources.length < 2) { el.innerHTML = ''; return; }
  el.innerHTML = ['all', ...sources].map((src) =>
    `<button class="chip" data-filter="${esc(src)}" aria-pressed="${s.filter === src}">${src === 'all' ? 'ALL' : esc(srcLabel(src))}</button>`).join('');
}

function renderEnd(s) {
  const end = $('#end');
  if (!end) return;
  const l = listOf(s);
  if (!s.ready && !s.error) end.innerHTML = `<div class="scanning more-loading">SCANNING ${esc(s.progress)}</div>`;
  else if (l.loading) end.innerHTML = '<div class="scanning">SCANNING</div>';
  else if (s.error || l.error) end.innerHTML = '<div class="err">UPLINK LOST<br><button class="btn" data-retry>RETRY</button></div>';
  else if (l.done) {
    const next = statusData?.next_sweep ? hhmm(new Date(statusData.next_sweep)) : '--:--';
    end.innerHTML = `<div class="eot">${radarSvg()}<b>END OF TRANSMISSION</b>YOU'RE CAUGHT UP · NEXT SWEEP ${esc(next)}</div>`;
  } else end.innerHTML = '';
}

async function loadMore() {
  const s = state;
  if (!s) return;
  if (!s.ready) { if (s.error) firstLoad(s).then(prefetchTabs); return; }
  const source = s.filter;
  const l = listOf(s);
  if (l.loading || l.done) return;
  const onScreen = () => state === s && s.ready && listOf(s) === l;
  l.loading = true;
  l.error = false;
  renderEnd(s);
  try {
    const r = await api.feed(s.tab, l.cursor, source === 'all' ? {} : { source });
    await preload(r.items, { maxMs: 4000 }); // whole cards, not cards that fill in
    l.items.push(...r.items);
    l.cursor = r.next_cursor;
    l.done = !r.next_cursor;
    if (onScreen()) appendItems(s, r.items);
  } catch {
    l.error = true;
  } finally {
    l.loading = false;
    if (onScreen()) {
      renderEnd(s);
      // sentinel may still be near the screen (short pages): keep going
      const sen = $('#sentinel');
      if (!l.done && !l.error && sen && sen.getBoundingClientRect().top < innerHeight + AHEAD_PX) loadMore();
    }
  }
}

const AHEAD_PX = 2500; // start on the next page this far before you reach it
const sentinelObs = new IntersectionObserver((e) => { if (e.some((x) => x.isIntersecting)) loadMore(); }, { rootMargin: `${AHEAD_PX}px 0px` });

feedEl.addEventListener('click', (e) => {
  const chip = e.target.closest('.chip');
  if (chip && state) {
    state.filter = chip.dataset.filter;
    drawList(state);
    return;
  }
  const tile = e.target.closest('[data-short]');
  if (tile) { pendingShortFocus = tile.dataset.short; go('shorts'); return; }
  if (e.target.closest('[data-goto-shorts]')) { go('shorts'); return; }
  if (e.target.closest('[data-retry]')) { loadMore(); return; }
  const exp = e.target.closest('.expand');
  if (exp) { exp.previousElementSibling?.classList.remove('clamp'); exp.remove(); return; }
  const img = e.target.closest('.img');
  if (img) { img.classList.toggle('true'); return; }
  if (detailClick(e)) return;
  const act = e.target.closest('[data-act]');
  const card = act?.closest('[data-id]');
  if (act && card) handleAction(act.dataset.act, card, act);
});

/* ---------------- detail view ---------------- */
const detailEl = $('#detail');
let detailFor = null;
let pushedDetail = false;

function openItem(id) {
  pushedDetail = true;
  location.hash = `${currentTab()}/item/${encodeURIComponent(id)}`;
}

/** Shared by the feed and the detail view: title, text, VIEW and context links open details. */
function detailClick(e) {
  const ctx = e.target.closest('[data-detail-id]');
  if (ctx) { e.preventDefault(); openItem(ctx.dataset.detailId); return true; }
  const trigger = e.target.closest('[data-detail]')
    || (!e.target.closest('a, button, details, video') && e.target.closest('.card .text:not(.clamp-open), .card .summary'));
  if (!trigger) return false;
  const id = trigger.closest('[data-id]')?.dataset.id;
  if (!id || trigger.closest('.detail')) return false;
  e.preventDefault();
  openItem(id);
  return true;
}

function closeDetailView() {
  if (pushedDetail && history.length > 1) history.back();
  else location.hash = currentTab();
}

async function openDetail(id) {
  if (detailFor === id) return;
  detailFor = id;
  document.body.classList.add('detail-open');
  if (currentTab() === 'shorts') shorts.deactivate();
  detailEl.hidden = false;
  detailEl.innerHTML = `<div class="detail-bar"><button class="btn" data-close-detail>‹ BACK</button><span>SIGNAL DETAIL</span></div>
    <div class="detail-body"><div class="scanning">DECRYPTING SIGNAL</div></div>`;
  detailEl.scrollTop = 0;
  const body = detailEl.querySelector('.detail-body');
  let item;
  try {
    item = await api.item(id);
  } catch {
    if (detailFor === id) body.innerHTML = '<div class="err">SIGNAL LOST</div>';
    return;
  }
  if (detailFor !== id) return;
  body.innerHTML = renderDetail(item);
  const box = body.querySelector('#comments');
  if (!item.comments_available) {
    if (item.source === 'x' && item.url) box.innerHTML = renderComments({ comments: [], url: item.url, note: 'Replies on X aren\'t collected yet.' });
    return;
  }
  box.innerHTML = '<div class="scanning">LOADING COMMENTS</div>';
  try {
    const d = await api.comments(id);
    if (detailFor === id) box.innerHTML = renderComments(d);
  } catch {
    if (detailFor === id) box.innerHTML = '<div class="err">COMMENTS UNAVAILABLE</div>';
  }
}

function closeDetail() {
  if (!detailFor) return;
  detailFor = null;
  pushedDetail = false;
  detailEl.hidden = true;
  detailEl.innerHTML = '';
  document.body.classList.remove('detail-open');
  if (currentTab() === 'shorts') shorts.activate();
}

detailEl.addEventListener('click', (e) => {
  if (e.target.closest('[data-close-detail]')) { closeDetailView(); return; }
  const ts = e.target.closest('[data-tstate]');
  if (ts) {
    const row = ts.closest('[data-topic]');
    row.querySelectorAll('[data-tstate]').forEach((b) => b.setAttribute('aria-pressed', String(b === ts)));
    api.topicState(Number(row.dataset.topic), ts.dataset.tstate)
      .then(() => toast(ts.dataset.tstate === 'follow' ? 'LOOKING FOR THIS TOPIC' : ts.dataset.tstate === 'avoid' ? 'TOPIC AVOIDED · HIDDEN ON NEXT REFRESH' : 'TOPIC RESET'))
      .catch(() => toast('NOT SAVED'));
    return;
  }
  const here = e.target.closest('a[data-detail]'); // already in this post's details
  if (here) { e.preventDefault(); $('#comments')?.scrollIntoView({ behavior: 'smooth' }); return; }
  const fold = e.target.closest('[data-fold]');
  if (fold) {
    const c = fold.closest('.cmt');
    fold.setAttribute('aria-expanded', String(!c.classList.toggle('folded')));
    // Walk the replies below it: hidden while any comment above them in the tree is folded.
    let under = null;
    for (const el of c.parentElement.querySelectorAll('.cmt')) {
      const depth = Number(el.dataset.depth);
      if (under !== null && depth > under) { el.hidden = true; continue; }
      el.hidden = false;
      under = el.classList.contains('folded') ? depth : null;
    }
    return;
  }
  const img = e.target.closest('.img');
  if (img) { img.classList.toggle('true'); return; }
  if (detailClick(e)) return;
  const act = e.target.closest('[data-act]');
  const card = act?.closest('[data-id]');
  if (act && card) handleAction(act.dataset.act, card, act);
});

/* ---------------- live score cards ---------------- */
// While a live (or about-to-start) game is on screen, refresh it in place every 30 s.
async function refreshLive() {
  if (document.visibilityState !== 'visible' || !state || feedEl.hidden) return;
  const cards = [...feedEl.querySelectorAll('.card.is-live, .card.is-soon')];
  if (!cards.length) return;
  let r;
  try { r = await api.items(cards.map((c) => c.dataset.id)); } catch { return; }
  for (const it of r.items) {
    const old = feedEl.querySelector(`.card[data-id="${CSS.escape(it.id)}"]`);
    if (!old) continue;
    const before = old.querySelector('.board')?.textContent;
    old.insertAdjacentHTML('afterend', renderItem(it));
    const fresh = old.nextElementSibling;
    old.remove();
    fresh.dataset.obs = '1';
    seenObs.observe(fresh);
    if (before !== fresh.querySelector('.board')?.textContent) fresh.classList.add('flash');
    for (const l of Object.values(state.lists)) {
      const i = l.items.findIndex((x) => x.id === it.id);
      if (i >= 0) l.items[i] = it;
    }
  }
}
setInterval(refreshLive, 30000);
document.addEventListener('visibilitychange', () => document.visibilityState === 'visible' && refreshLive());

/* ---------------- refresh ---------------- */
async function refresh() {
  const btn = $('#refreshBtn');
  btn.classList.add('busy');
  const tab = currentTab();
  try {
    await api.refreshNow(tab).catch(() => {}); // fresh scoreboards first (server rate-limits this)
    await loadStatus();
    if (tab === 'shorts') { shorts.reset(); await shorts.activate(); }
    else {
      // The old list stays up until the new one is complete, then everything changes at once.
      const s = newState(tab);
      s.filter = states[tab]?.filter || 'all';
      await firstLoad(s);
      if (!s.ready) { toast('UPLINK LOST'); return; }
      for (const t of Object.keys(states)) delete states[t];
      states[tab] = s;
      if (shownTab === tab) { state = null; show(tab); window.scrollTo(0, 0); } else if (shownTab !== 'shorts') show(shownTab);
      prefetchTabs();
    }
    toast('SWEEP COMPLETE');
  } finally {
    setTimeout(() => btn.classList.remove('busy'), 600);
  }
}
$('#refreshBtn').innerHTML = radarSvg();

/* ---------------- pull to refresh ---------------- */
const ptr = $('#ptr');
ptr.querySelector('.ptr-radar').innerHTML = radarSvg();
const PTR_AT = 64;
let ptrStart = null;
let ptrPull = 0;
let ptrBusy = false;
const canPull = () => !ptrBusy && !detailFor && !settingsOpen && currentTab() !== 'shorts' && window.scrollY <= 0
  && !document.querySelector('dialog[open]') && $('#boot').hidden;
function setPull(px, mode = '') {
  ptr.style.height = `${px}px`;
  const main = $('#main');
  main.style.transform = px ? `translateY(${px}px)` : '';
  main.classList.toggle('pulling', mode === 'drag');
  ptr.classList.toggle('dragging', mode === 'drag');
  ptr.classList.toggle('ready', px >= PTR_AT && mode !== 'busy');
  ptr.classList.toggle('busy', mode === 'busy');
  ptr.querySelector('.ptr-txt').textContent = mode === 'busy' ? 'SCANNING' : px >= PTR_AT ? 'RELEASE TO SCAN' : 'PULL TO SCAN';
}
window.addEventListener('touchstart', (e) => {
  ptrStart = canPull() && e.touches.length === 1 ? e.touches[0].clientY : null;
  ptrPull = 0;
}, { passive: true });
window.addEventListener('touchmove', (e) => {
  if (ptrStart == null) return;
  const dy = e.touches[0].clientY - ptrStart;
  if (dy <= 0 || window.scrollY > 0) { ptrStart = null; setPull(0); return; }
  ptrPull = Math.min(110, dy * 0.5);
  setPull(ptrPull, 'drag');
}, { passive: true });
window.addEventListener('touchend', async () => {
  if (ptrStart == null) return;
  ptrStart = null;
  if (ptrPull >= PTR_AT) {
    ptrBusy = true;
    setPull(56, 'busy');
    try { await refresh(); } finally { ptrBusy = false; }
  }
  setPull(0);
}, { passive: true });
$('#refreshBtn').addEventListener('click', refresh);
$('#logo').addEventListener('click', () => go(currentTab()));

/* ---------------- status ---------------- */
let statusData = null;
async function loadStatus() {
  try {
    statusData = await api.status();
  } catch {
    statusData = null;
  }
  renderStatus();
  return statusData;
}

function renderStatus() {
  const btn = $('#uplinkBtn');
  const st = statusData;
  btn.classList.remove('warn', 'down');
  if (!st) {
    $('#uplinkText').textContent = 'UPLINK LOST';
    btn.classList.add('down');
    $('#statusBody').innerHTML = '<p class="err">CANNOT REACH CHUNKRAT</p>';
    return;
  }
  const cs = st.collectors || [];
  const ok = cs.filter((c) => c.state === 'ok').length;
  $('#uplinkText').innerHTML = `<span class="ul-lbl">UPLINK </span>${ok}/${cs.length}`;
  if (cs.some((c) => c.state === 'down')) btn.classList.add('down');
  else if (ok < cs.length) btn.classList.add('warn');

  const w = st.worker;
  $('#statusBody').innerHTML = `
    <table class="st-table">
      <thead><tr><th>SOURCE</th><th>NODE</th><th>LAST</th><th>24H</th><th>STATE</th></tr></thead>
      <tbody>${cs.map((c) => `<tr>
        <td>${esc(c.name)}</td><td class="dim">${esc(c.node)}</td><td>${esc(ago(c.last_run))}</td>
        <td>${esc(c.items_24h)}</td><td class="st-${esc(c.state)}">${esc(String(c.state).toUpperCase())}</td></tr>`).join('')}
      </tbody>
    </table>
    ${w ? `<div class="worker">RANKING WORKER · ${esc(w.node)}<br>
      <span class="${w.state === 'running' ? '' : 'warn'}">${esc(String(w.state).toUpperCase())}</span>${w.note ? ` · ${esc(w.note)}` : ''}<br>
      <span class="dim">QUEUE: ${esc(w.queue ?? 0)} UNSCORED</span></div>` : ''}
    <p class="dim small">NEXT SWEEP ${st.next_sweep ? esc(hhmm(new Date(st.next_sweep))) : '--:--'}</p>`;
}

/* ---------------- dialogs ---------------- */
$('#uplinkBtn').addEventListener('click', () => $('#statusDlg').showModal());
$('#settingsBtn').addEventListener('click', () => { pushedOverlay = true; location.hash = `${currentTab()}/settings`; });
document.querySelectorAll('dialog').forEach((d) => {
  d.addEventListener('click', (e) => { if (e.target === d || e.target.closest('[data-close]')) d.close(); });
});
$('#sim').hidden = !MOCK;

/* ---------------- settings page ---------------- */
// Display options (this device only) sit at the bottom of the settings page.
const display = {
  html: () => `
    <div class="set-row"><span>PHOSPHOR</span>
      <div class="seg" data-set="theme"><button data-v="green">GREEN</button><button data-v="amber">AMBER</button></div></div>
    <div class="set-row"><span>CRT EFFECTS</span>
      <div class="seg" data-set="fx"><button data-v="on">ON</button><button data-v="off">OFF</button></div></div>
    <div class="set-row"><span>TINT IMAGES</span>
      <div class="seg" data-set="phosphor"><button data-v="on">ON</button><button data-v="off">OFF</button></div></div>
    <div class="set-row"><span>BOOT SEQUENCE</span><button class="btn" data-replay-boot>REPLAY</button></div>
    <p class="dim small">${MOCK ? 'DATA SOURCE: SIMULATION (MOCK)' : 'DATA SOURCE: LIVE API'}</p>
    <p class="dim small">KEYS: J/K NEXT/PREV · R REFRESH · 1–6 CHANNELS · ESC CLOSE</p>`,
  bind(rootEl) {
    rootEl.querySelectorAll('.seg[data-set]').forEach((seg) => seg.addEventListener('click', (e) => {
      const b = e.target.closest('button');
      if (!b) return;
      settings[seg.dataset.set] = b.dataset.v;
      store.set(seg.dataset.set, b.dataset.v);
      applySettings();
    }));
    rootEl.querySelector('[data-replay-boot]')?.addEventListener('click', () => boot(true));
    applySettings();
  },
};
const settingsEl = $('#settingsPage');
const settingsPage = new SettingsPage(settingsEl, { api, toast, display });
let settingsOpen = false;
function openSettings() {
  if (settingsOpen) return;
  settingsOpen = true;
  document.body.classList.add('detail-open');
  if (currentTab() === 'shorts') shorts.deactivate();
  settingsEl.hidden = false;
  settingsEl.scrollTop = 0;
  settingsPage.show();
}
function closeSettings() {
  if (!settingsOpen) return;
  settingsOpen = false;
  settingsEl.hidden = true;
  settingsEl.innerHTML = '';
  if (!detailFor) document.body.classList.remove('detail-open');
  if (currentTab() === 'shorts' && !detailFor) shorts.activate();
}
settingsEl.addEventListener('click', (e) => {
  if (e.target.closest('[data-close-settings]')) closeOverlay();
});

/* ---------------- clock ---------------- */
const tickClock = () => { $('#clock').textContent = hhmm(); };
tickClock();
setInterval(tickClock, 15000);

/* ---------------- keyboard ---------------- */
document.addEventListener('keydown', (e) => {
  if (e.target.closest('input, textarea, dialog') || e.metaKey || e.ctrlKey || e.altKey) return;
  if (detailFor || settingsOpen) { if (e.key === 'Escape') closeOverlay(); return; }
  const k = e.key.toLowerCase();
  if (/^[1-6]$/.test(k)) { go(TABS[+k - 1].id); return; }
  if (k === 'r') { refresh(); return; }
  if (k !== 'j' && k !== 'k') return;
  const dir = k === 'j' ? 1 : -1;
  if (currentTab() === 'shorts') { shorts.step(dir); return; }
  const cards = [...feedEl.querySelectorAll('#list > .card, #list > .strip')].filter((c) => c.style.display !== 'none' && !c.hidden);
  const off = (parseFloat(getComputedStyle(root).getPropertyValue('--hud-h')) || 52) + 70;
  const y = window.scrollY + off;
  const target = dir > 0
    ? cards.find((c) => c.offsetTop > y + 4)
    : [...cards].reverse().find((c) => c.offsetTop < y - 4);
  if (target) window.scrollTo({ top: target.offsetTop - off + 10, behavior: 'smooth' });
});

/* ---------------- boot sequence ---------------- */
async function boot(force = false) {
  let done = false;
  try { done = sessionStorage.getItem('relay.booted') === '1'; } catch { /* ignore */ }
  if (!force && (done || matchMedia('(prefers-reduced-motion: reduce)').matches)) return;
  try { sessionStorage.setItem('relay.booted', '1'); } catch { /* ignore */ }

  const st = statusData;
  const dots = (name) => `${name} `.padEnd(17, '.');
  const lines = [
    ['RELAY // PERSONAL SIGNAL TERMINAL', 'hi'],
    ['NODE CHUNKRAT · INTERFACE REV 0.1', 'd'],
    ['', ''],
    [`${dots('DISPLAY')} OK`, 'ok'],
    [`${dots('CHUNKRAT UPLINK')} ${st ? 'OK' : 'NO CARRIER'}`, st ? 'ok' : 'bad'],
    ...(st?.collectors || []).map((c) => [
      `${dots(c.name)} ${(c.state === 'ok' ? 'OK' : String(c.state).toUpperCase()).padEnd(5)} ${String(c.items_24h).padStart(4)} NEW`,
      c.state === 'ok' ? 'ok' : c.state === 'stale' ? 'warn' : 'bad',
    ]),
    ...(st?.worker ? [[`${dots('RANKING WORKER')} ${String(st.worker.state).toUpperCase()}`, st.worker.state === 'running' ? 'ok' : 'warn']] : []),
    ['', ''],
    ...(st?.priority ? [[`PRIORITY ONE: ${st.priority}`, 'warn']] : []),
    ['READY.', 'ok'],
  ];

  const el = $('#boot');
  el.hidden = false;
  el.classList.remove('out');
  el.innerHTML = '<div class="lines"></div><div class="skip">TAP TO SKIP</div>';
  const out = el.querySelector('.lines');
  let skip = false;
  const finish = () => {
    if (skip) return;
    skip = true;
    el.classList.add('out');
    setTimeout(() => { el.hidden = true; }, 460);
  };
  el.onclick = finish;
  const onKey = () => { finish(); document.removeEventListener('keydown', onKey); };
  document.addEventListener('keydown', onKey);

  for (const [text, cls] of lines) {
    if (skip) return;
    out.insertAdjacentHTML('beforeend', `<div class="${cls}">${esc(text) || '&nbsp;'}</div>`);
    await new Promise((r) => setTimeout(r, text ? 85 : 40));
  }
  await new Promise((r) => setTimeout(r, 450));
  finish();
}

/* ---------------- start ---------------- */
(async () => {
  await loadStatus();
  boot();
  route();
})();

if ('serviceWorker' in navigator && !new URLSearchParams(location.search).has('nosw')) {
  navigator.serviceWorker.register('sw.js', { updateViaCache: 'none' })
    .then((reg) => {
      // Check for a new version whenever the app comes back to the foreground (installed PWAs rarely reload).
      document.addEventListener('visibilitychange', () => document.visibilityState === 'visible' && reg.update().catch(() => {}));
    })
    .catch(() => {});
}
