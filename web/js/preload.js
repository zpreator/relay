// Fetches photos ahead of time, in the order given (best posts first), a few at a time.
import { imageSrc } from './util.js';

const AT_ONCE = 8;
const KEEP = 600; // finished photos we hold on to, so the browser doesn't drop them before they're shown
const known = new Map(); // address -> { img, ready }
const queue = [];
let active = 0;

function pump() {
  while (active < AT_ONCE && queue.length) {
    const job = queue.shift();
    active += 1;
    job.img.onload = job.img.onerror = () => { active -= 1; job.done(); pump(); };
    job.img.src = job.url;
  }
}

function fetchPhoto(url) {
  let hit = known.get(url);
  if (!hit) {
    const img = new Image();
    hit = { img, ready: new Promise((done) => queue.push({ url, img, done })) };
    known.set(url, hit);
    if (known.size > KEEP) known.delete(known.keys().next().value);
  }
  return hit.ready;
}

/** Every photo a card shows, at the size it shows it. */
function photosOf(item) {
  const own = [item.media || [], ...(item.context || []).map((c) => c.media || [])];
  return own.flatMap((media) => {
    const map = media.find((m) => m.role === 'map');
    const rest = media.filter((m) => m.role !== 'map');
    const video = rest.find((m) => m.type === 'video');
    const shown = video ? [video] : rest.filter((m) => m.type === 'image').slice(0, 4);
    return [map && imageSrc(map, 1), ...shown.map((m) => imageSrc(m, shown.length))];
  }).filter(Boolean);
}

/** Resolves when the items' photos are in, or after `maxMs`. Late ones keep loading. */
export function preload(items, { maxMs = 0, onProgress } = {}) {
  const urls = [...new Set(items.flatMap(photosOf))];
  let n = 0;
  onProgress?.(0, urls.length);
  const all = Promise.all(urls.map((u) => fetchPhoto(u).then(() => onProgress?.(++n, urls.length))));
  if (maxMs) { // someone is waiting for these: they go ahead of background work
    const first = new Set(urls);
    queue.sort((a, b) => first.has(b.url) - first.has(a.url));
  }
  pump();
  return maxMs ? Promise.race([all, new Promise((r) => setTimeout(r, maxMs))]) : all;
}
