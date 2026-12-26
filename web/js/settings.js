// Settings page (#<tab>/settings): the personal algorithm.
import { esc } from './util.js';

const SOURCE_LABEL = {
  x: 'X', instagram: 'INSTAGRAM', linkedin: 'LINKEDIN', reddit: 'REDDIT', strava: 'STRAVA',
  hn: 'HACKER NEWS', rss: 'RSS / NEWS', espn: 'SPORTS', youtube: 'YOUTUBE', tiktok: 'TIKTOK',
};
const PEOPLE_LABEL = { x: 'X', instagram: 'INSTAGRAM', linkedin: 'LINKEDIN', strava: 'STRAVA', reddit: 'REDDIT' };
const STATE_LABEL = { follow: 'LOOK FOR', neutral: '·', avoid: 'AVOID' };

export class SettingsPage {
  constructor(el, { api, toast, display }) {
    this.el = el;
    this.api = api;
    this.toast = toast;
    this.display = display; // { html(): string, bind(root) } for theme/effects controls
    this.filter = 'all';
    this.open = new Set();
    this.saveTimer = null;
    el.addEventListener('click', (e) => this.click(e));
    el.addEventListener('input', (e) => this.input(e));
    el.addEventListener('change', (e) => this.change(e));
    el.addEventListener('submit', (e) => this.submit(e));
  }

  async show() {
    this.el.innerHTML = `<div class="detail-bar"><button class="btn" data-close-settings>‹ BACK</button><span>PERSONAL ALGORITHM</span></div>
      <div class="detail-body settings-body"><div class="scanning">LOADING SETTINGS</div></div>`;
    try {
      [this.prefs, this.topics] = await Promise.all([this.api.settings(), this.api.topics()]);
    } catch {
      this.el.querySelector('.settings-body').innerHTML = '<div class="err">SETTINGS UNAVAILABLE</div>';
      return;
    }
    this.render();
  }

  render() {
    const p = this.prefs;
    this.el.querySelector('.settings-body').innerHTML = `
      <section class="set-sec" id="set-topics">${this.topicsHtml()}</section>
      <section class="set-sec"><h3>// FEED MIX</h3>
        <p class="dim small">How much of each source reaches your feeds. 1× is normal, 0 hides it from MIX.</p>
        ${Object.keys(SOURCE_LABEL).map((s) => slider(`mix.${s}`, SOURCE_LABEL[s], p.mix?.[s] ?? 1, 0, 3)).join('')}
        <h4>DISCOVERY</h4>
        <p class="dim small">Posts from accounts you don't follow on X, Instagram, LinkedIn, Reddit and Strava, relative to the people you follow (1×).</p>
        ${slider('discovery.topic', 'MATCHES YOUR TOPICS', p.discovery?.topic ?? 0.7, 0, 2)}
        ${slider('discovery.other', 'EVERYTHING ELSE', p.discovery?.other ?? 0.2, 0, 2)}
      </section>
      <section class="set-sec"><h3>// PEOPLE</h3>
        <p class="dim small">Their posts go to the PEOPLE tab and rank higher everywhere. Handles without @.</p>
        ${Object.keys(PEOPLE_LABEL).map((s) => listEditor(`people.${s}`, PEOPLE_LABEL[s], p.people?.[s] || [], 'handle')).join('')}
      </section>
      <section class="set-sec"><h3>// REDDIT</h3>
        ${listEditor('subreddits', 'SUBREDDITS', p.subreddits || [], 'e.g. LocalLLaMA')}
      </section>
      <section class="set-sec"><h3>// STRAVA GOALS</h3>
        <p class="dim small">Checked against your own Strava activities. When you fall behind pace, a card tells you what's left.</p>
        <div class="goals">${(p.goals || []).map((g, i) => goalRow(g, i)).join('')}</div>
        <button class="btn" data-add-goal>+ ADD GOAL</button>
      </section>
      <section class="set-sec"><h3>// DISPLAY</h3>${this.display.html()}</section>`;
    this.display.bind(this.el);
  }

  topicsHtml() {
    const t = this.topics;
    const note = !t.tagger
      ? '<p class="sim-note">TOPIC TAGGER OFFLINE · ADD AN ANTHROPIC API KEY ON THE SERVER</p>'
      : t.untagged ? `<p class="dim small">${t.untagged} recent posts still waiting for topics.</p>` : '';
    const match = (x) => this.filter === 'all' || x.state === this.filter;
    const cats = t.categories.map((c) => ({ ...c, topics: c.topics.filter(match) })).filter((c) => c.topics.length);
    return `<h3>// TOPICS <span class="dim small">LAST ${esc(t.days)} DAYS</span></h3>
      <p class="dim small">Every post is tagged with what it's about. LOOK FOR brings more of a topic in from discovery; AVOID hides it everywhere.</p>
      ${note}
      <div class="chips">${[['all', 'ALL'], ['follow', 'LOOKING FOR'], ['avoid', 'AVOIDED']].map(([v, l]) =>
        `<button class="chip" data-topic-filter="${v}" aria-pressed="${this.filter === v}">${l}</button>`).join('')}</div>
      <form class="add-topic" data-add-topic><input name="label" maxlength="60" placeholder="Add a topic to look for" autocomplete="off"><button class="btn">ADD</button></form>
      ${cats.length ? cats.map((c) => `
        <details class="tcat" data-cat="${esc(c.category)}"${this.open.has(c.category) || this.filter !== 'all' ? ' open' : ''}>
          <summary><span>${esc(c.category)}</span><span class="dim">${esc(c.seen)} SEEN · ${esc(c.kept)} KEPT</span></summary>
          ${c.topics.map((x) => `<div class="trow" data-topic="${esc(x.id)}">
            <span class="tname">${esc(x.label)}</span>
            <span class="tstat dim">${esc(x.seen)} SEEN · ${esc(x.kept)} KEPT</span>
            <span class="seg tseg">${['follow', 'neutral', 'avoid'].map((s) =>
              `<button data-tstate="${s}" aria-pressed="${x.state === s}" class="ts-${s}">${STATE_LABEL[s]}</button>`).join('')}</span>
          </div>`).join('')}
        </details>`).join('') : '<p class="dim">No topics yet. They appear as posts get tagged.</p>'}`;
  }

  async click(e) {
    const f = e.target.closest('[data-topic-filter]');
    if (f) { this.filter = f.dataset.topicFilter; this.rerenderTopics(); return; }
    const ts = e.target.closest('[data-tstate]');
    if (ts) {
      const row = ts.closest('[data-topic]');
      const id = Number(row.dataset.topic);
      const state = ts.dataset.tstate;
      row.querySelectorAll('[data-tstate]').forEach((b) => b.setAttribute('aria-pressed', String(b === ts)));
      for (const c of this.topics.categories) for (const x of c.topics) if (x.id === id) x.state = state;
      try { await this.api.topicState(id, state); this.toast(state === 'follow' ? 'LOOKING FOR THIS TOPIC' : state === 'avoid' ? 'TOPIC AVOIDED' : 'TOPIC RESET'); }
      catch { this.toast('NOT SAVED'); }
      return;
    }
    const rm = e.target.closest('[data-remove]');
    if (rm) { const path = rm.dataset.remove; this.setList(path, this.getList(path).filter((x) => x !== rm.dataset.value)); this.render(); this.save(); return; }
    if (e.target.closest('[data-add-goal]')) {
      this.prefs.goals = [...(this.prefs.goals || []), { sport: 'run', period: 'week', km: 20 }];
      this.render(); this.save(); return;
    }
    const dg = e.target.closest('[data-del-goal]');
    if (dg) { this.prefs.goals.splice(Number(dg.dataset.delGoal), 1); this.render(); this.save(); }
  }

  input(e) {
    const r = e.target.closest('input[type=range][data-path]');
    if (!r) return;
    r.parentElement.querySelector('output').textContent = `${Number(r.value).toFixed(1)}×`;
    const [grp, key] = r.dataset.path.split('.');
    this.prefs[grp][key] = Number(r.value);
    this.save();
  }

  change(e) {
    const g = e.target.closest('[data-goal]');
    if (!g) return;
    const i = Number(g.dataset.goal);
    const goal = this.prefs.goals[i];
    goal[e.target.name] = e.target.name === 'km' ? Number(e.target.value) : e.target.value;
    this.save();
  }

  async submit(e) {
    e.preventDefault();
    const add = e.target.closest('[data-add-topic]');
    if (add) {
      const label = add.label.value.trim();
      if (!label) return;
      try {
        await this.api.addTopic(label);
        this.topics = await this.api.topics();
        add.label.value = '';
        this.toast('LOOKING FOR THIS TOPIC');
        this.rerenderTopics();
      } catch { this.toast('NOT SAVED'); }
      return;
    }
    const list = e.target.closest('[data-list]');
    if (list) {
      const v = list.value.value.trim().replace(/^@/, '').replace(/^\/?r\//, '');
      if (!v) return;
      const path = list.dataset.list;
      this.setList(path, [...new Set([...this.getList(path), v.toLowerCase()])]);
      this.render();
      this.save();
    }
  }

  getList(path) {
    const [a, b] = path.split('.');
    return (b ? this.prefs[a]?.[b] : this.prefs[a]) || [];
  }

  setList(path, v) {
    const [a, b] = path.split('.');
    if (b) this.prefs[a][b] = v; else this.prefs[a] = v;
  }

  rerenderTopics() {
    const sec = this.el.querySelector('#set-topics');
    sec.querySelectorAll('details.tcat[open]').forEach((d) => this.open.add(d.dataset.cat));
    sec.querySelectorAll('details.tcat:not([open])').forEach((d) => this.open.delete(d.dataset.cat));
    sec.innerHTML = this.topicsHtml();
  }

  /** Debounced: sliders fire many times while dragging. */
  save() {
    clearTimeout(this.saveTimer);
    this.saveTimer = setTimeout(async () => {
      const { mix, discovery, people, subreddits, goals } = this.prefs;
      try { this.prefs = await this.api.saveSettings({ mix, discovery, people, subreddits, goals }); this.toast('SAVED · APPLIES ON NEXT REFRESH'); }
      catch { this.toast('NOT SAVED'); }
    }, 600);
  }
}

function slider(path, label, value, min, max) {
  return `<label class="slider"><span>${esc(label)}</span>
    <input type="range" min="${min}" max="${max}" step="0.1" value="${esc(value)}" data-path="${esc(path)}">
    <output>${Number(value).toFixed(1)}×</output></label>`;
}

function listEditor(path, label, items, placeholder) {
  return `<div class="listed"><div class="listed-head">${esc(label)} <span class="dim">${items.length}</span></div>
    <div class="tags">${items.map((v) => `<span class="tagchip">${esc(v)}<button data-remove="${esc(path)}" data-value="${esc(v)}" aria-label="Remove ${esc(v)}">✕</button></span>`).join('')}</div>
    <form data-list="${esc(path)}"><input name="value" placeholder="${esc(placeholder)}" autocomplete="off" autocapitalize="off"><button class="btn">ADD</button></form></div>`;
}

function goalRow(g, i) {
  const sports = ['run', 'ride', 'walk', 'hike', 'swim'];
  return `<div class="goal-row" data-goal="${i}">
    <select name="sport">${sports.map((s) => `<option value="${s}"${g.sport === s ? ' selected' : ''}>${s.toUpperCase()}</option>`).join('')}</select>
    <input name="km" type="number" min="1" max="10000" step="1" value="${esc(g.km)}"><span class="dim">KM PER</span>
    <select name="period"><option value="week"${g.period !== 'month' ? ' selected' : ''}>WEEK</option><option value="month"${g.period === 'month' ? ' selected' : ''}>MONTH</option></select>
    <button class="btn" data-del-goal="${i}" aria-label="Remove goal">✕</button></div>`;
}
