const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ESC[c]);

/** Links: only http(s). */
export function safeUrl(u) {
  try {
    const x = new URL(u, location.href);
    return x.protocol === 'http:' || x.protocol === 'https:' ? x.href : '#';
  } catch { return '#'; }
}

/** Media sources: http(s), same-origin paths, or inline images. */
export function safeSrc(u) {
  if (typeof u !== 'string') return '';
  if (u.startsWith('data:image/')) return u;
  return safeUrl(u) === '#' ? '' : u;
}

/** A photo's (or video poster's) address: the small copy when the server has one. `n` = photos in the grid. */
export function imageSrc(m, n = 1) {
  const full = safeSrc(m.type === 'video' ? m.poster : m.url);
  return m.thumb ? `${safeSrc(m.thumb)}?w=${n > 1 ? 640 : 1080}` : full;
}

export function host(u) {
  try { return new URL(u).hostname.replace(/^www\./, ''); } catch { return ''; }
}

export function ago(iso) {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return '';
  const m = Math.max(0, Math.round((Date.now() - t) / 60000));
  if (m < 1) return 'NOW';
  if (m < 60) return `${m}M`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}H`;
  const d = Math.floor(h / 24);
  return d < 30 ? `${d}D` : new Date(t).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }).toUpperCase();
}

export const hhmm = (d = new Date()) =>
  `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;

export function compact(n) {
  if (n == null) return '';
  if (n >= 1e6) return `${(n / 1e6).toFixed(1).replace(/\.0$/, '')}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(1).replace(/\.0$/, '')}K`;
  return String(n);
}

/** Plain text -> escaped paragraphs. */
export function paras(text) {
  return String(text ?? '')
    .split(/\n{2,}/)
    .map((p) => `<p>${esc(p).replace(/\n/g, '<br>')}</p>`)
    .join('');
}

/** localStorage that never throws (private mode, blocked storage). */
export const store = {
  get(k, fallback) {
    try { const v = localStorage.getItem(`relay.${k}`); return v ?? fallback; } catch { return fallback; }
  },
  set(k, v) {
    try { localStorage.setItem(`relay.${k}`, v); } catch { /* ignore */ }
  },
};

export const radarSvg = () => `<svg class="radar" viewBox="0 0 40 40" aria-hidden="true">
  <g fill="none" stroke="currentColor" stroke-width="1.4">
    <circle cx="20" cy="20" r="17" opacity=".55"/><circle cx="20" cy="20" r="11" opacity=".4"/><circle cx="20" cy="20" r="5" opacity=".3"/>
    <line x1="20" y1="2" x2="20" y2="38" opacity=".2"/><line x1="2" y1="20" x2="38" y2="20" opacity=".2"/>
    <line class="sweep" x1="20" y1="20" x2="20" y2="3"/>
  </g>
  <circle class="blip" cx="27.5" cy="11.5" r="2" fill="var(--alert)"/>
</svg>`;
