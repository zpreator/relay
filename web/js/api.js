// Thin client for the Relay backend. Contract: docs/api.md
import { CONFIG } from './config.js';
import * as mock from './mock.js';

const params = new URLSearchParams(location.search);
export const MOCK = params.has('mock') ? params.get('mock') !== '0' : CONFIG.mock;

async function call(path, opts = {}) {
  const res = await fetch(path, {
    credentials: 'same-origin', // Cloudflare Access cookie
    ...opts,
    headers: { Accept: 'application/json', ...(opts.body ? { 'Content-Type': 'application/json' } : {}), ...opts.headers },
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.status === 204 ? null : res.json();
}

const post = (path, body) => call(path, { method: 'POST', body: JSON.stringify(body) });

export const api = {
  /** @returns {Promise<{items: object[], next_cursor: string|null}>} */
  feed(tab, cursor, { limit = CONFIG.pageSize, source, heads } = {}) {
    if (MOCK) return mock.feed(tab, cursor, limit, { source, heads });
    const q = new URLSearchParams({ tab, limit: String(limit) });
    if (cursor) q.set('cursor', cursor);
    if (source) q.set('source', source);
    if (heads) q.set('heads', String(heads));
    return call(`/api/feed?${q}`);
  },
  item(id) {
    return MOCK ? mock.item(id) : call(`/api/items/${encodeURIComponent(id)}`);
  },
  comments(id) {
    return MOCK ? mock.comments(id) : call(`/api/items/${encodeURIComponent(id)}/comments`);
  },
  settings() {
    return MOCK ? mock.settings() : call('/api/settings');
  },
  saveSettings(body) {
    return MOCK ? mock.saveSettings(body) : call('/api/settings', { method: 'PUT', body: JSON.stringify(body) });
  },
  topics() {
    return MOCK ? mock.topics() : call('/api/topics');
  },
  topicState(id, state) {
    if (MOCK) return Promise.resolve({ ok: true });
    return call(`/api/topics/${id}`, { method: 'PUT', body: JSON.stringify({ state }) });
  },
  addTopic(label) {
    if (MOCK) return Promise.resolve({ id: 0 });
    return post('/api/topics', { label, state: 'follow' });
  },
  refreshNow(tab) {
    if (MOCK) return Promise.resolve({ scores_refreshed: false });
    return call(`/api/refresh?tab=${encodeURIComponent(tab)}`, { method: 'POST' });
  },
  items(ids) {
    if (MOCK) return mock.items(ids);
    return call(`/api/items?ids=${encodeURIComponent(ids.join(','))}`);
  },
  status() {
    return MOCK ? mock.status() : call('/api/status');
  },
  /** action: up | unup | down | undo | more | mute | unmute | open */
  feedback(itemId, action, extra = {}) {
    if (MOCK) return Promise.resolve({ ok: true });
    return post('/api/feedback', { item_id: itemId, action, ...extra });
  },
  seen(itemIds) {
    if (MOCK || !itemIds.length) return Promise.resolve();
    return post('/api/seen', { item_ids: itemIds });
  },
};
