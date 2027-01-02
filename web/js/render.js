// Item -> HTML. Every string from the API goes through esc()/safeUrl()/safeSrc().
import { esc, safeUrl, safeSrc, imageSrc, host, ago, compact, paras, radarSvg } from './util.js';

const SRC = {
  x: 'X', instagram: 'IG', reddit: 'REDDIT', linkedin: 'LINKEDIN', bluesky: 'BSKY', hn: 'HN',
  strava: 'STRAVA', arxiv: 'ARXIV', rss: 'RSS', tiktok: 'TIKTOK', youtube: 'YT', espn: 'ESPN', wire: 'WIRE',
};
export const srcLabel = (s) => SRC[s] || String(s || '?').toUpperCase();
const srcTag = (s) => `<span class="src src-${esc(s)}">${esc(srcLabel(s))}</span>`;

function quality(item) {
  const q = Math.max(0, Math.min(5, Math.round(item.llm?.quality || 0)));
  if (!q) return '';
  return `<span class="q" title="Quality ${q}/5 (graded)" aria-label="Quality ${q} of 5">${'▮'.repeat(q)}<span class="q-off">${'▮'.repeat(5 - q)}</span></span>`;
}

const time = (item) => `<time datetime="${esc(item.posted_at)}">${esc(ago(item.posted_at))}</time>`;

function meta(item, extra = '', { showTime = true } = {}) {
  const a = item.author || {};
  return `<div class="meta">${srcTag(item.source)}${extra}
    ${item.discovery ? '<span class="tag-disc" title="Not from accounts you follow">◇ DISCOVERY</span>' : ''}
    ${a.name ? `<span class="who">${esc(a.name)}</span>` : ''}
    ${a.handle && a.handle !== a.name ? `<span class="handle">${esc(a.handle)}</span>` : ''}
    <span class="spacer"></span>${quality(item)}${showTime ? time(item) : ''}</div>`;
}

const why = (item) => (item.llm?.why ? `<p class="why"><span>AI ›</span> ${esc(item.llm.why)}</p>` : '');

function media(item, { trueColor = false } = {}) {
  const vid = (item.media || []).find((m) => m.type === 'video' && safeSrc(m.url));
  if (vid) {
    const poster = imageSrc(vid);
    return `<div class="media n1"><div class="vid"><video controls playsinline preload="none" src="${esc(safeSrc(vid.url))}"${poster ? ` poster="${esc(poster)}"` : ''}></video></div></div>`;
  }
  const imgs = (item.media || []).filter((m) => m.type === 'image' && m.role !== 'map' && safeSrc(m.url));
  if (!imgs.length) return '';
  const n = Math.min(imgs.length, 4);
  return `<div class="media n${n}">${imgs.slice(0, 4).map((m) =>
    `<button class="img${trueColor ? ' true' : ''}" aria-label="Toggle true color"><img src="${esc(imageSrc(m, n))}" alt="${esc(m.alt || '')}" decoding="async"></button>`).join('')}</div>`;
}

function duration(s) {
  const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, sec = Math.round(s % 60);
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}` : `${m}:${String(sec).padStart(2, '0')}`;
}

/** Strava activity: sport, distance, time, pace or speed, climb. */
function activity(item) {
  const m = item.metrics || {};
  if (!m.distance_m && !m.moving_s) return '';
  const km = (m.distance_m || 0) / 1000;
  const sport = String(m.sport || 'activity').toUpperCase();
  const parts = [`<b>${esc(sport)}</b>`];
  if (km) parts.push(`${km.toFixed(km < 10 ? 2 : 1)} KM`);
  if (m.moving_s) parts.push(duration(m.moving_s));
  if (km && m.moving_s) {
    parts.push(['RUN', 'WALK', 'HIKE'].includes(sport)
      ? `${duration(m.moving_s / km)} /KM`
      : `${(km / (m.moving_s / 3600)).toFixed(1)} KM/H`);
  }
  if (m.elev_m) parts.push(`▲ ${Math.round(m.elev_m)} M`);
  return `<div class="activity">${parts.join(' · ')}</div>`;
}

/** Strava: the route drawn on a map, with the place. */
function route(item) {
  const map = (item.media || []).find((m) => m.role === 'map' && safeSrc(m.url));
  const place = item.metrics?.location;
  if (!map) return place ? `<div class="place">⌖ ${esc(place)}</div>` : '';
  return `<figure class="route">${place ? `<figcaption class="place">⌖ ${esc(place)}</figcaption>` : ''}<img src="${
    esc(imageSrc(map))}" alt="Route map${place ? `, ${esc(place)}` : ''}"></figure>`;
}

function metrics(item) {
  const m = item.metrics || {};
  const parts = [];
  if (m.score != null) parts.push(`▲ ${compact(m.score)} PTS`);
  if (m.likes != null) parts.push(`♥ ${compact(m.likes)}`);
  if (m.comments != null) {
    const label = `${compact(m.comments)} COMMENTS`;
    parts.push(['reddit', 'hn'].includes(item.source) && m.comments ? `<a href="#" data-detail>${label} ›</a>` : label);
  }
  if (m.reposts != null) parts.push(`${compact(m.reposts)} REPOSTS`);
  return parts.length ? `<div class="metrics">${parts.join(' · ')}</div>` : '';
}

function actions(item, { mute = true } = {}) {
  const handle = item.author?.handle;
  return `<div class="actions">
    <button data-act="up" aria-pressed="false" title="Keep: more like this in ranking">▲ KEEP</button>
    <button data-act="down" title="Drop this signal">▼ DROP</button>
    <button data-act="more" title="Find more like this">≈ MORE</button>
    ${mute && handle ? '<button data-act="mute" title="Mute this author">⌀ MUTE</button>' : ''}
    <button data-detail title="Details, article and comments">▤ VIEW</button>
    ${item.url ? `<a data-act="open" href="${esc(safeUrl(item.url))}" target="_blank" rel="noopener noreferrer">↗ OPEN</a>` : ''}
  </div>`;
}

/** Reply/quote/repost context: the post this one answers, embeds or re-shares.
 *  The header opens it in Relay when we have it, otherwise on the original site. */
function context(item, kind) {
  return (item.context || []).filter((c) => c.kind === kind).map((c) => {
    const h = c.author?.handle ? `@${String(c.author.handle).replace(/^@/, '')}` : (c.author?.name || '');
    const attrs = c.item_id
      ? `href="#" data-detail-id="${esc(c.item_id)}"`
      : c.url ? `href="${esc(safeUrl(c.url))}" target="_blank" rel="noopener noreferrer"` : '';
    if (kind === 'repost') {
      return `<div class="ctx ctx-repost"><a class="ctx-lbl" ${attrs}>↻ REPOSTED BY ${esc(h)}</a></div>`;
    }
    const lbl = kind === 'quote' ? 'QUOTING' : 'REPLYING TO';
    const body = c.text
      ? `<span class="ctx-text">${esc(c.text)}</span>`
      : (c.media?.length ? '' : '<span class="ctx-text dim">Original post not captured. Open it on the site.</span>');
    return `<div class="ctx ctx-${kind}">
      <a class="ctx-lbl" ${attrs}>↳ ${lbl} ${esc(h)}${c.item_id ? ' ›' : ' ↗'}</a>
      ${body}
      ${c.media?.length ? media({ media: c.media }) : ''}
    </div>`;
  }).join('');
}

function body(item) {
  let h = '';
  if (item.title) {
    h += `<h3 class="title"><a href="#" data-detail>${esc(item.title)}</a></h3>`;
    if (item.url && item.source !== 'reddit') h += `<div class="domain">${esc(host(item.url))}</div>`;
  }
  h += context(item, 'repost') + context(item, 'reply_to');
  const text = item.text || '';
  const sum = item.llm?.summary;
  if (sum && text.length > 420) {
    h += `<p class="summary"><span class="lbl">SUMMARY</span>${esc(sum)}</p>
          <details class="full"><summary>FULL TEXT</summary><div class="text">${paras(text)}</div></details>`;
  } else if (text) {
    h += `<div class="text clamp">${paras(text)}</div>`;
  } else if (sum) {
    h += `<p class="summary">${esc(sum)}</p>`;
  } else if (item.excerpt) {
    h += `<p class="summary excerpt"><span class="lbl">EXCERPT</span>${esc(item.excerpt)}</p>`;
  }
  h += context(item, 'quote');
  return h;
}

const card = (item, cls, inner) =>
  `<article class="card ${cls}" data-id="${esc(item.id)}" data-source="${esc(item.source)}" data-author="${esc(item.author?.handle || '')}">${inner}</article>`;

function post(item) {
  return card(item, `post${item.own ? ' own' : ''}`, meta(item) + body(item) + activity(item) + route(item) + media(item) + metrics(item) + why(item) + actions(item));
}

function goal(item) {
  const g = item.goal || {};
  const pct = (v) => Math.max(0, Math.min(100, (100 * (v || 0)) / (g.target_km || 1)));
  return card(item, 'goal',
    `<div class="event-bar"><span>GOAL CHECK</span><span>${esc(String(g.period || 'week').toUpperCase())}LY ${esc(String(g.sport || '').toUpperCase())}</span></div>
     <h3 class="title">${esc(item.title)}</h3>
     <div class="gbar" role="img" aria-label="${esc(g.done_km)} of ${esc(g.target_km)} km; pace needs ${esc(g.expected_km)}">
       <span class="gdone" style="width:${pct(g.done_km)}%"></span><span class="gpace" style="left:${pct(g.expected_km)}%"></span></div>
     <div class="gnums"><span>${esc(g.done_km)} KM DONE</span><span>PACE NEEDS ${esc(g.expected_km)}</span><span>GOAL ${esc(g.target_km)}</span></div>
     ${item.text ? `<p class="summary">${esc(item.text)}</p>` : ''}
     <div class="actions"><a class="btn" href="https://www.strava.com/dashboard" target="_blank" rel="noopener noreferrer">OPEN STRAVA ↗</a></div>`);
}

function event(item) {
  const label = item.event?.label || 'LIFE EVENT';
  return card(item, 'event',
    `<div class="event-bar"><span>PRIORITY ONE</span><span>${esc(label)}</span></div>` +
    meta(item) + body(item) + media(item, { trueColor: true }) + why(item) + actions(item, { mute: false }));
}

function cluster(item) {
  const srcs = item.cluster?.sources || [];
  const breaking = item.cluster?.breaking;
  const list = srcs.length
    ? `<details class="sources"><summary>${srcs.length} SOURCES CORRELATED</summary><ul>${srcs.map((s) =>
        `<li><b>${esc(s.name)}</b><a href="${esc(safeUrl(s.url))}" target="_blank" rel="noopener noreferrer">${esc(s.headline || s.url)}</a></li>`).join('')}</ul></details>`
    : '';
  return card(item, `cluster${breaking ? ' is-breaking' : ''}`,
    meta(item, breaking ? '<span class="breaking">BREAKING</span>' : '') +
    `<h3 class="title">${esc(item.title)}</h3>` +
    (item.llm?.summary ? `<p class="summary">${esc(item.llm.summary)}</p>` : '') +
    media(item) + list + why(item) + actions(item, { mute: false }));
}

function brief(item) {
  const sections = item.brief?.sections || [];
  const d = new Date(item.posted_at);
  const stamp = Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' }).toUpperCase();
  return card(item, 'brief',
    `<div class="hz"></div><div class="brief-head"><h2>DAILY BRIEFING</h2><span>${esc(stamp)} · 0600</span></div>` +
    sections.map((s) => `<h4>// ${esc(s.heading)}</h4><ul>${(s.bullets || []).map((b) => `<li>${esc(b)}</li>`).join('')}</ul>`).join('') +
    (item.brief?.footer ? `<p class="why"><span>AI ›</span> ${esc(item.brief.footer)}</p>` : '') +
    actions(item, { mute: false }));
}

function score(item) {
  const s = item.score || {};
  const rows = [s.away, s.home].filter(Boolean);
  const top = Math.max(...rows.map((r) => r.score ?? -1));
  const live = s.status === 'live';
  const cls = `score${live ? ' is-live' : ''}${s.status === 'scheduled' ? ' is-soon' : ''}`;
  return card(item, cls,
    meta({ ...item, author: {} }, `<span>${esc(s.league || '')}</span>${live ? '<span class="live">LIVE</span>' : `<span>${esc(s.status === 'scheduled' ? 'UPCOMING' : String(s.status || '').toUpperCase())}</span>`}`, { showTime: false }) +
    `<table class="board">${rows.map((r) =>
      `<tr class="${r.score === top ? 'lead' : ''}"><td>${esc(r.name)}${r.record ? `<span class="rec">${esc(r.record)}</span>` : ''}</td><td class="pts">${esc(r.score ?? '–')}</td></tr>`).join('')}</table>` +
    (s.period ? `<p class="period">${esc(s.period)}</p>` : '') +
    (item.text ? `<div class="text" style="margin-top:8px">${paras(item.text)}</div>` : '') +
    why(item) + actions(item, { mute: false }));
}

export function renderItem(item) {
  switch (item.kind) {
    case 'brief': return brief(item);
    case 'event': return event(item);
    case 'cluster': return cluster(item);
    case 'score': return score(item);
    case 'goal': return goal(item);
    default: return post(item);
  }
}

export function renderStrip(shorts) {
  return `<section class="strip" data-source="shorts" aria-label="Shorts">
    <div class="strip-head"><span>// SHORTS INTERCEPTED</span><button data-goto-shorts>VIEW ALL ›</button></div>
    <div class="strip-row">${shorts.map((s) => {
      const poster = safeSrc(s.media?.[0]?.poster || s.media?.[0]?.url);
      return `<button class="tile${poster ? '' : ' nosignal'}" data-short="${esc(s.id)}" aria-label="Short by ${esc(s.author?.handle || '')}">
        ${poster ? `<img src="${esc(poster)}" alt="" loading="lazy">` : ''}${srcTag(s.source)}
        <span class="cap">${esc(s.author?.handle || '')}</span></button>`;
    }).join('')}</div></section>`;
}

export function renderShort(item) {
  if (item.kind === 'marker') {
    const n = Number(item.new_count) || 0;
    return `<article class="short marker-short" data-id="${esc(item.id)}"><div class="eot" style="padding-top:28vh">
      ${radarSvg()}<b>YOU'RE CAUGHT UP</b>
      ${n ? `${n} NEW SINCE YOUR LAST SESSION` : 'NOTHING NEW SINCE YOUR LAST SESSION'}<br>
      <span class="dim">KEEP SCROLLING FOR SHORTS YOU'VE ALREADY SEEN ▼</span></div></article>`;
  }
  const m = item.media?.[0] || {};
  const video = m.type === 'video' && safeSrc(m.url);
  const poster = safeSrc(m.poster || (m.type === 'image' ? m.url : ''));
  return `<article class="short" data-id="${esc(item.id)}" data-author="${esc(item.author?.handle || '')}">
    <div class="short-media${video ? '' : ' nosignal'}">
      ${video
        ? `<video data-src="${esc(video)}${poster ? '' : '#t=0.1'}" ${poster ? `poster="${esc(poster)}"` : ''} muted playsinline loop preload="none"></video>`
        : poster ? `<img src="${esc(poster)}" alt="">` : ''}
    </div>
    <div class="short-frame"><span class="rec">● REC</span><span class="tc">00:00:00</span></div>
    <div class="short-info">
      ${meta(item)}
      ${item.text ? `<p>${esc(item.text)}</p>` : ''}
      ${why(item)}
    </div>
    <div class="short-actions">
      <button data-act="up" aria-pressed="false" aria-label="Keep">▲<small>KEEP</small></button>
      <button data-act="down" aria-label="Drop">▼<small>DROP</small></button>
      <button data-act="more" aria-label="More like this">≈<small>MORE</small></button>
      <button data-act="sound" aria-label="Toggle sound">♪<small class="snd">MUTED</small></button>
      ${item.url ? `<a data-act="open" href="${esc(safeUrl(item.url))}" target="_blank" rel="noopener noreferrer" aria-label="Open original">↗<small>OPEN</small></a>` : ''}
    </div>
  </article>`;
}

/* ---------------- detail view ---------------- */

/** Article text from the extractor: one paragraph per line. */
function readerParas(text) {
  return String(text || '').split(/\n+/).map((p) => p.trim()).filter(Boolean)
    .map((p) => `<p>${esc(p)}</p>`).join('');
}

function linkify(escaped) {
  return escaped.replace(/https?:\/\/[^\s<"]+/g, (u) => `<a href="${u}" target="_blank" rel="noopener noreferrer">${u}</a>`);
}

export function renderDetail(item) {
  const sum = item.llm?.summary
    ? `<p class="summary"><span class="lbl">AI SUMMARY</span>${esc(item.llm.summary)}</p>`
    : (!item.text && item.excerpt ? `<p class="summary excerpt"><span class="lbl">EXCERPT</span>${esc(item.excerpt)}</p>` : '');
  const words = item.article ? item.article.split(/\s+/).length : 0;
  const reader = item.article
    ? `<section class="reader"><h4>// ARTICLE · ${esc(host(item.url))} · ${Math.max(1, Math.round(words / 230))} MIN READ</h4>${readerParas(item.article)}</section>`
    : '';
  let core;
  if (item.kind === 'score' || item.kind === 'event' || item.kind === 'cluster' || item.kind === 'brief') {
    core = renderItem(item);
  } else {
    core = card(item, 'post detail-card',
      meta(item) +
      (item.title ? `<h3 class="title">${esc(item.title)}</h3>${item.url ? `<div class="domain">${esc(host(item.url))}</div>` : ''}` : '') +
      context(item, 'repost') + context(item, 'reply_to') + sum +
      (item.text ? `<div class="text">${paras(item.text)}</div>` : '') +
      context(item, 'quote') + activity(item) + route(item) +
      media(item, { trueColor: true }) + metrics(item) + why(item) +
      actions(item).replace('<button data-detail title="Details, article and comments">▤ VIEW</button>', ''));
  }
  const tlabel = { follow: 'LOOK FOR', neutral: '·', avoid: 'AVOID' };
  const topics = item.topics?.length
    ? `<section class="dtopics"><h4>// TOPICS</h4>${item.topics.map((t) => `<div class="trow" data-topic="${esc(t.id)}">
        <span class="tname">${esc(t.label)} <span class="dim">${esc(t.category)}</span></span>
        <span class="seg tseg">${['follow', 'neutral', 'avoid'].map((st) =>
          `<button data-tstate="${st}" aria-pressed="${t.state === st}" class="ts-${st}">${tlabel[st]}</button>`).join('')}</span></div>`).join('')}</section>`
    : '';
  return core + topics + reader + '<section class="comments" id="comments"></section>';
}

export function renderComments(d) {
  const link = d.url ? `<a class="btn" href="${esc(safeUrl(d.url))}" target="_blank" rel="noopener noreferrer">OPEN THREAD ON SITE ↗</a>` : '';
  if (!d.comments?.length) return `<h4>// COMMENTS</h4><p class="dim small">${esc(d.note || 'No comments yet.')}</p>${link}`;
  const held = d.total > d.comments.length ? ` · TOP ${d.comments.length}` : '';
  const replies = (i) => {
    let n = 0;
    while (d.comments[i + 1 + n] && d.comments[i + 1 + n].depth > d.comments[i].depth) n += 1;
    return n;
  };
  return `<h4>// COMMENTS · ${esc(d.total)}${held}${d.fetched_at ? ` · AS OF ${esc(ago(d.fetched_at))}` : ''}</h4>` + d.comments.map((c, i) =>
    `<div class="cmt" data-depth="${Number(c.depth) || 0}" style="--d:${Math.min(6, Number(c.depth) || 0)}">
      <button class="cmt-meta" data-fold aria-expanded="true" title="Hide or show this comment and its replies"><span class="fold"></span> <b>${esc(c.author || '[deleted]')}</b>${
        c.score != null ? ` · ▲ ${esc(compact(c.score))}` : ''} · ${esc(ago(c.posted_at))}${replies(i) ? `<span class="kids"> · ${replies(i)} REPLIES HIDDEN</span>` : ''}</button>
      <div class="cmt-text">${linkify(paras(c.text))}</div>
    </div>`).join('') + link;
}
