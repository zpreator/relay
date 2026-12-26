// Full-screen vertical shorts player: snap scrolling, autoplay the visible clip.
import { renderShort } from './render.js';

export class Shorts {
  constructor(el, { api, onAction, toast }) {
    this.el = el;
    this.api = api;
    this.onAction = onAction;
    this.toast = toast;
    this.reset();

    this.playObs = new IntersectionObserver((entries) => {
      for (const e of entries) {
        const v = e.target.querySelector('video');
        if (e.isIntersecting && e.intersectionRatio >= 0.7) {
          this.current = e.target;
          this.window();
          if (v && this.active) { v.muted = this.muted; v.play().catch(() => {}); }
          if (!e.target.classList.contains('marker-short')) this.onSeen?.(e.target.dataset.id);
          // keep one page ahead
          const all = this.el.querySelectorAll('.short');
          if (all[all.length - 2] === e.target || all[all.length - 1] === e.target) this.load();
        } else if (v) {
          v.pause();
        }
      }
    }, { root: el, threshold: [0, 0.7] });

    el.addEventListener('click', (e) => this.click(e));
    this.tick = setInterval(() => this.timecode(), 500);
  }

  /** Only the current clip and the next one hold a video; the rest release theirs.
   *  Keeping every watched clip loaded is what made scrolling slow down after a few. */
  window() {
    const all = [...this.el.querySelectorAll('.short')];
    const at = all.indexOf(this.current);
    all.forEach((s, i) => {
      const v = s.querySelector('video');
      if (!v) return;
      const near = i === at || i === at + 1;
      if (near && !v.getAttribute('src')) {
        v.preload = i === at ? 'auto' : 'metadata';
        v.src = v.dataset.src;
      } else if (!near && v.getAttribute('src')) {
        v.pause();
        v.removeAttribute('src');
        v.load(); // drops the decoded frames and buffered data
      }
    });
  }

  reset() {
    this.items = [];
    this.cursor = null;
    this.done = false;
    this.loading = null;
    this.muted = true;
    this.current = null;
    this.el.innerHTML = '';
  }

  async activate(focusId) {
    this.active = true;
    if (!this.items.length) await this.load();
    if (focusId) await this.focus(focusId);
    if (this.current) this.window();
    this.current?.querySelector('video')?.play().catch(() => {});
  }

  deactivate() {
    this.active = false;
    this.el.querySelectorAll('video').forEach((v) => v.pause());
  }

  load() {
    if (this.done) return Promise.resolve();
    if (this.loading) return this.loading;
    this.loading = (async () => {
      try {
        const r = await this.api.feed('shorts', this.cursor);
        this.items.push(...r.items);
        this.el.insertAdjacentHTML('beforeend', r.items.map(renderShort).join(''));
        this.el.querySelectorAll('.short:not([data-obs])').forEach((s) => { s.dataset.obs = '1'; this.playObs.observe(s); });
        this.cursor = r.next_cursor;
        this.done = !r.next_cursor;
        if (this.done && this.items.length) {
          this.el.insertAdjacentHTML('beforeend', '<article class="short eot-short"><div class="eot" style="padding-top:35vh"><b>END OF TRANSMISSION</b>THAT\'S EVERY SHORT FROM THE LAST 60 DAYS</div></article>');
        }
      } catch {
        this.toast('SHORTS UPLINK LOST');
      } finally {
        this.loading = null;
      }
    })();
    return this.loading;
  }

  async focus(id) {
    for (let i = 0; i < 5; i++) {
      const el = this.el.querySelector(`.short[data-id="${CSS.escape(id)}"]`);
      if (el) { this.el.scrollTo({ top: el.offsetTop - this.el.offsetTop, behavior: 'instant' }); return; }
      if (this.done) return;
      await this.load();
    }
  }

  step(dir) {
    const h = this.el.clientHeight;
    this.el.scrollBy({ top: dir * h, behavior: 'smooth' });
  }

  timecode() {
    const v = this.current?.querySelector('video');
    const tc = this.current?.querySelector('.tc');
    if (!tc) return;
    const t = v ? v.currentTime : (performance.now() / 1000) % 3600;
    const s = Math.floor(t);
    tc.textContent = [Math.floor(s / 3600), Math.floor(s / 60) % 60, s % 60].map((n) => String(n).padStart(2, '0')).join(':');
  }

  click(e) {
    const short = e.target.closest('.short');
    if (!short) return;
    const act = e.target.closest('[data-act]');
    if (!act) {
      // tap on the clip: play/pause
      const v = short.querySelector('video');
      if (!v) return;
      if (v.paused) { v.play().catch(() => {}); short.querySelector('.paused-badge')?.remove(); }
      else { v.pause(); short.insertAdjacentHTML('beforeend', '<div class="paused-badge">PAUSED</div>'); }
      return;
    }
    const kind = act.dataset.act;
    if (kind === 'sound') {
      this.muted = !this.muted;
      this.el.querySelectorAll('video').forEach((v) => { v.muted = this.muted; });
      this.el.querySelectorAll('.snd').forEach((s) => { s.textContent = this.muted ? 'MUTED' : 'SOUND'; });
      if (!short.querySelector('video')) this.toast('NO MEDIA IN SIMULATION MODE');
      return;
    }
    if (kind === 'down') { this.step(1); }
    this.onAction(kind, short, act);
  }
}
