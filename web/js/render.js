// Item -> HTML. Every string from the API goes through esc()/safeUrl()/safeSrc().
import { esc, safeUrl, safeSrc, host, ago, compact, paras } from './util.js';

const SRC = {
  x: 'X', instagram: 'IG', reddit: 'REDDIT', linkedin: 'LINKEDIN', bluesky: 'BSKY', hn: 'HN',
  arxiv: 'ARXIV', rss: 'RSS', tiktok: 'TIKTOK', youtube: 'YT', espn: 'ESPN', wire: 'WIRE',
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
    const poster = safeSrc(vid.poster);
    return `<div class="media n1"><div class="vid"><video controls playsinline preload="none" src="${esc(safeSrc(vid.url))}"${poster ? ` poster="${esc(poster)}"` : ''}></video></div></div>`;
  }
  const imgs = (item.media || []).filter((m) => m.type === 'image' && safeSrc(m.url));
  if (!imgs.length) return '';
  const n = Math.min(imgs.length, 4);
  return `<div class="media n${n}">${imgs.slice(0, 4).map((m) =>
    `<button class="img${trueColor ? ' true' : ''}" aria-label="Toggle true color"><img src="${esc(safeSrc(m.url))}" alt="${esc(m.alt || '')}" loading="lazy" decoding="async"></button>`).join('')}</div>`;
}

function metrics(item) {
  const m = item.metrics || {};
  const parts = [];
  if (m.score != null) parts.push(`▲ ${compact(m.score)} PTS`);
  if (m.likes != null) parts.push(`♥ ${compact(m.likes)}`);
  if (m.comments != null) parts.push(`${compact(m.comments)} COMMENTS`);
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
    ${item.url ? `<a data-act="open" href="${esc(safeUrl(item.url))}" target="_blank" rel="noopener noreferrer">↗ OPEN</a>` : ''}
  </div>`;
}

function body(item) {
  let h = '';
  if (item.title) {
    h += `<h3 class="title">${item.url ? `<a href="${esc(safeUrl(item.url))}" target="_blank" rel="noopener noreferrer" data-act="open">${esc(item.title)}</a>` : esc(item.title)}</h3>`;
    if (item.url && item.source !== 'reddit') h += `<div class="domain">${esc(host(item.url))}</div>`;
  }
  const text = item.text || '';
  const sum = item.llm?.summary;
  if (sum && text.length > 420) {
    h += `<p class="summary"><span class="lbl">SUMMARY</span>${esc(sum)}</p>
          <details class="full"><summary>FULL TEXT</summary><div class="text">${paras(text)}</div></details>`;
  } else if (text) {
    h += `<div class="text clamp">${paras(text)}</div>`;
  } else if (sum) {
    h += `<p class="summary">${esc(sum)}</p>`;
  }
  return h;
}

const card = (item, cls, inner) =>
  `<article class="card ${cls}" data-id="${esc(item.id)}" data-source="${esc(item.source)}" data-author="${esc(item.author?.handle || '')}">${inner}</article>`;

function post(item) {
  return card(item, 'post', meta(item) + body(item) + media(item) + metrics(item) + why(item) + actions(item));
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
  const m = item.media?.[0] || {};
  const video = m.type === 'video' && safeSrc(m.url);
  const poster = safeSrc(m.poster || (m.type === 'image' ? m.url : ''));
  return `<article class="short" data-id="${esc(item.id)}" data-author="${esc(item.author?.handle || '')}">
    <div class="short-media${video ? '' : ' nosignal'}">
      ${video
        ? `<video src="${esc(video)}${poster ? '' : '#t=0.1'}" ${poster ? `poster="${esc(poster)}"` : ''} muted playsinline loop preload="${poster ? 'none' : 'metadata'}"></video>`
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
