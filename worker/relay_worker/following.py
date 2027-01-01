"""`once following <site>`: the accounts the owner follows on X, Instagram, LinkedIn or Strava.

Runs only when asked, one site per run, never on the schedule. It reads the owner's own lists and nothing
else: no other profiles, no followers. On these pages the button beside each name unfollows or removes that
person, so nothing here clicks inside a list. The only click in this file opens Instagram's list from the
count on the owner's profile; everything else is opening a page and scrolling.
"""

from __future__ import annotations

import html
import json
import random
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from .browser import ProfileBusy, WrongUser, block_notifications, open_profile
from .collectors.base import LOGIN_WALL, LoginNeeded, RateLimited, is_private, walk
from .collectors.x import _Capture
from .config import Config

MAX_ACCOUNTS = 3000
IDLE_ROUNDS = 6  # scrolls in a row that bring nobody new before the list counts as finished


@dataclass
class Account:
    handle: str
    name: str | None = None
    url: str | None = None
    kind: str = "person"  # person | page


@dataclass
class Section:
    """One list on a site (LinkedIn has three)."""
    label: str
    expected: int | None = None  # the count the site shows
    accounts: dict[str, Account] = field(default_factory=dict)

    def add(self, a: Account | None) -> None:
        if not a or not a.handle:
            return
        known = self.accounts.setdefault(unquote(a.handle).lower(), a)
        known.name = known.name or a.name

    def report(self) -> str:
        n = len(self.accounts)
        if self.expected is None:
            return f"{self.label}: read {n}; the site's own count wasn't found"
        gap = self.expected - n
        return f"{self.label}: read {n}, site shows {self.expected}" + (
            " (whole list)" if gap == 0 else f" ({gap} missing)" if gap > 0 else f" ({-gap} more than shown)")


def count_of(text: str | None) -> int | None:
    """'1,234 following' -> 1234. Shortened counts ('1.2K') aren't exact, so they don't count."""
    m = re.search(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d+)(?![\d.,]*\s?[KMkm]\b)(?![.,]\d)", text or "")
    return int(m.group(1).replace(",", "")) if m else None


class Site:
    name = ""
    domain = ""
    visible_js = "() => []"  # handles on screen, for the dry run's capture

    def __init__(self) -> None:
        self.sections: list[Section] = []
        self.owner: str | None = None
        self._queue: list = []
        self._limited: str | None = None
        self.capture: _Capture | None = None

    # ---- shared plumbing

    def watch(self, page) -> None:
        def on_response(resp) -> None:
            host = urlsplit(resp.url).hostname or ""
            if not (host == self.domain or host.endswith("." + self.domain)):
                return
            if resp.status == 429:
                self._limited = resp.url.split("?")[0]
            elif self.wants(resp.url):
                self._queue.append(resp)
        page.on("response", on_response)

    def wants(self, url: str) -> bool:
        return False

    def parse_body(self, body: str) -> list[Account]:
        try:
            data = json.loads(body)
        except ValueError:
            return []
        return [] if is_private(data) else self.parse(data)

    def parse(self, data: Any) -> list[Account]:
        return []

    def rows(self, page) -> list[Account]:
        return []

    def check(self, page) -> None:
        if LOGIN_WALL.search(page.url):
            raise LoginNeeded(page.url.split("?")[0])
        if self._limited:
            raise RateLimited(self._limited)

    def harvest(self, page, section: Section) -> None:
        while self._queue:
            try:
                body = self._queue.pop(0).text()
            except Exception:
                continue  # no longer available
            for a in self.parse_body(body):
                section.add(a)
        for a in self.rows(page):
            section.add(a)
        if self.capture:
            self.capture.save()

    def open(self, page, url: str) -> None:
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_timeout(random.uniform(4000, 6000))
        self.check(page)

    def scroll(self, page, section: Section) -> None:
        """Wheel down the middle of the page (or the open list) until nobody new turns up."""
        vp = page.viewport_size or {"width": 1280, "height": 900}
        page.mouse.move(vp["width"] * 0.5, vp["height"] * 0.55)
        self.harvest(page, section)
        idle = 0
        while idle < IDLE_ROUNDS and len(section.accounts) < MAX_ACCOUNTS:
            before = len(section.accounts)
            if idle == IDLE_ROUNDS // 2:  # a stalled list often loads its next batch after a small move back up
                page.mouse.wheel(0, -900)
                page.wait_for_timeout(random.uniform(1500, 3000))
            page.mouse.wheel(0, random.randint(900, 1600))
            page.wait_for_timeout(random.uniform(1500, 3500))
            self.check(page)
            self.harvest(page, section)
            idle = 0 if len(section.accounts) > before else idle + 1
            if section.expected and len(section.accounts) >= section.expected:
                break

    def read(self, page) -> None:
        raise NotImplementedError


def _href(page, selector: str) -> str | None:
    el = page.query_selector(selector)
    return el.get_attribute("href") if el else None


class XSite(Site):
    name, domain = "x", "x.com"
    visible_js = """() => [...new Set([...document.querySelectorAll('main a[href^="/"]')]
      .map(a => a.getAttribute('href').slice(1)).filter(h => /^\\w{3,15}$/.test(h)))].slice(0, 200)"""

    def wants(self, url: str) -> bool:
        parts = urlsplit(url)
        op = parts.path.rsplit("/", 1)[-1]
        if self.owner and parts.path.lower() == f"/{self.owner}/following".lower():
            return True  # the page itself: the first 50 rows are built into it
        return "/graphql/" in parts.path and "follow" in op.lower() and not re.search(r"whotofollow|followers|timeline", op, re.I)

    def parse_body(self, body: str) -> list[Account]:
        if not body.lstrip().startswith("<"):
            return super().parse_body(body)
        out = []
        for m in re.finditer(r'"following_timeline":', body):
            try:
                out += self.parse(json.JSONDecoder().raw_decode(body, m.end())[0])
            except ValueError:
                continue
        return out

    def parse(self, data: Any) -> list[Account]:
        out = []
        for entry, _ in walk(data):
            if not str(entry.get("entry_id") or entry.get("entryId") or "").startswith("user-"):
                continue  # only list rows: not cursors, "who to follow" modules or the profile itself
            item = (entry.get("content") or {}).get("itemContent") or {}
            user = (item.get("user_results") or {}).get("result") or {}
            core, legacy = user.get("core") or {}, user.get("legacy") or {}
            handle = core.get("screen_name") or legacy.get("screen_name")
            if handle:
                out.append(Account(handle, core.get("name") or legacy.get("name"), f"https://x.com/{handle}"))
        return out

    def read(self, page) -> None:
        self.open(page, "https://x.com/home")
        page.wait_for_selector('a[aria-label="Profile"]', timeout=20_000)
        self.owner = (_href(page, 'a[aria-label="Profile"]') or "").strip("/")
        if not re.fullmatch(r"\w{1,15}", self.owner):
            raise LoginNeeded("x.com/home (no signed-in account)")
        section = Section("following")
        self.sections.append(section)
        self.open(page, f"https://x.com/{self.owner}")
        link = page.query_selector(f'a[href="/{self.owner}/following" i]')
        section.expected = count_of(link.inner_text()) if link else None
        self._queue.clear()
        self.open(page, f"https://x.com/{self.owner}/following")
        self.scroll(page, section)


_IG_ROWS = r"""() => {
  const box = document.querySelector('[role="dialog"]'), out = new Map();
  if (!box) return [];
  const stop = [...box.querySelectorAll('h1, h2, h3, h4, span')].find(e => /^Suggested for you$/i.test(e.textContent.trim()));
  for (const a of box.querySelectorAll('a[href^="/"]')) {
    if (stop && (stop.compareDocumentPosition(a) & Node.DOCUMENT_POSITION_FOLLOWING)) continue;
    const m = a.getAttribute('href').match(/^\/([\w.]+)\/$/);
    if (m) out.set(m[1], { handle: m[1], name: null });
  }
  return [...out.values()];
}"""


class InstagramSite(Site):
    name, domain = "instagram", "instagram.com"
    saw_json = False
    visible_js = """() => [...new Set([...document.querySelectorAll('[role="dialog"] a[href^="/"]')]
      .map(a => a.getAttribute('href').split('/')[1]).filter(Boolean))].slice(0, 200)"""

    def wants(self, url: str) -> bool:
        return bool(re.search(r"/friendships/\d+/following/", urlsplit(url).path))

    def parse(self, data: Any) -> list[Account]:
        users = data.get("users") if isinstance(data, dict) else None
        self.saw_json = self.saw_json or bool(users)
        return [Account(u["username"], u.get("full_name") or None, f"https://www.instagram.com/{u['username']}/")
                for u in users or [] if isinstance(u, dict) and u.get("username")]

    def rows(self, page) -> list[Account]:
        """The open list itself, used only when its JSON isn't where we expect it."""
        if self.saw_json:
            return []
        return [Account(r["handle"], r["name"], f"https://www.instagram.com/{r['handle']}/")
                for r in page.evaluate(_IG_ROWS) if r["handle"] != self.owner]

    def read(self, page) -> None:
        self.open(page, "https://www.instagram.com/")
        m = re.search(r'"xdt_viewer":\{"user":\{"username":"([\w.]+)"', page.content())
        if not m:
            raise LoginNeeded("instagram.com (no signed-in account)")
        self.owner = m.group(1)
        section = Section("following")
        self.sections.append(section)
        self.open(page, f"https://www.instagram.com/{self.owner}/")
        link = page.locator("a").filter(has_text=re.compile(r"^\s*[\d.,]+[KM]?\s+following\s*$", re.I)).first
        link.wait_for(timeout=20_000)
        section.expected = count_of(link.inner_text())
        for _ in range(4):  # an early click does nothing until the page's scripts have loaded
            if page.locator('[role="dialog"]').count():
                break
            link.click()  # the owner's own "N following" count: opens the list
            page.wait_for_timeout(random.uniform(2500, 4000))
        self.check(page)
        if not page.locator('[role="dialog"]').count():
            print("  the Following list did not open")
            return
        self.scroll(page, section)


_LI_ROWS = r"""() => {
  const root = document.querySelector('main') || document.body, by = new Map();
  for (const a of root.querySelectorAll('a[href*="/in/"], a[href*="/company/"], a[href*="/school/"], a[href*="/showcase/"]')) {
    if (a.closest('aside')) continue;
    const m = (a.getAttribute('href') || '').match(/^(?:https:\/\/www\.linkedin\.com)?\/(in|company|school|showcase)\/([^\/?#]+)/);
    if (!m) continue;
    const text = (a.innerText || '').split('\n').map(s => s.trim()).filter(Boolean)[0] || null;
    const key = m[1] + '/' + m[2], old = by.get(key);
    by.set(key, { type: m[1], slug: m[2], name: (old && old.name) || text });
  }
  return [...by.values()];
}"""


class LinkedInSite(Site):
    name, domain = "linkedin", "linkedin.com"
    visible_js = "() => (" + _LI_ROWS + ")().map(r => r.slug).slice(0, 200)"
    lists = (
        ("connections", "https://www.linkedin.com/mynetwork/invite-connect/connections/", "in"),
        ("people followed", "https://www.linkedin.com/mynetwork/network-manager/people-follow/following/", "in"),
        ("pages followed", "https://www.linkedin.com/mynetwork/network-manager/company/", "page"),
    )
    want = "in"
    # A followed page's link holds its number; the page's own data pairs that number with its name.
    _COMPANY = re.compile(r'fsd_company:(\d+),COMPANY\)"(?:(?!"entityUrn").)*?"navigationUrl":"https://www\.linkedin\.com'
                          r'/(?:company|school|showcase)/([^/"?]+)', re.S)

    def __init__(self) -> None:
        super().__init__()
        self.slugs: dict[str, str] = {}

    def wants(self, url: str) -> bool:
        path = urlsplit(url).path
        return path == "/voyager/api/graphql" or path.startswith("/mynetwork/network-manager/company") \
            or path.endswith("/rsc-action/actions/pagination")

    def parse_body(self, body: str) -> list[Account]:
        if self.want == "in":  # the next batch of people; their names are filled in from the page
            return [Account(quote(s), None, f"https://www.linkedin.com/in/{quote(s)}/")
                    for s in dict.fromkeys(re.findall(r'"pageKey":"profile_view_base","title":"","url":"/in/([^/"\\]+)/"', body))]
        if self.want == "page":
            if body.lstrip().startswith("<"):
                body = html.unescape(body)
            self.slugs.update(self._COMPANY.findall(body))
        return []  # followed pages are read from the page itself; this only supplies names for numbers

    def name_pages(self, section: Section) -> None:
        accounts = list(section.accounts.values())
        section.accounts = {}
        for a in accounts:
            slug = self.slugs.get(a.handle)
            if slug:
                a.handle, a.url = slug, f"https://www.linkedin.com/company/{slug}/"
            section.add(a)
        numbers = sum(a.handle.isdigit() for a in section.accounts.values())
        if numbers:
            print(f"  {numbers} pages are listed by number because LinkedIn didn't give their name")

    def rows(self, page) -> list[Account]:
        out = []
        for r in page.evaluate(_LI_ROWS):
            person = r["type"] == "in"
            if person == (self.want == "in"):
                out.append(Account(r["slug"], r["name"], f"https://www.linkedin.com/{r['type']}/{r['slug']}/",
                                   "person" if person else "page"))
        return out

    def read(self, page) -> None:
        for label, url, self.want in self.lists:
            section = Section(label)
            self.sections.append(section)
            self.open(page, url)
            page.wait_for_timeout(random.uniform(2000, 4000))
            text = page.evaluate("() => (document.querySelector('main') || document.body).innerText.slice(0, 3000)")
            m = re.search(r"([\d,]+)\s+(?:connections?|people|pages?|companies)\b|following\s+([\d,]+)\s+", text, re.I)
            section.expected = count_of(m.group(1) or m.group(2)) if m else None
            self.scroll(page, section)
            if self.want == "page":
                self.name_pages(section)


_ST_ROWS = r"""() => {
  const out = new Map();
  for (const a of document.querySelectorAll('li a[href^="/athletes/"], li a[href^="https://www.strava.com/athletes/"]')) {
    if (a.closest('header, nav, footer, #global-header')) continue;
    const m = a.getAttribute('href').match(/\/athletes\/(\d+)$/);
    if (!m) continue;
    const name = (a.innerText || '').trim().split('\n')[0] || a.getAttribute('title') || null;
    out.set(m[1], { id: m[1], name: (out.get(m[1]) || {}).name || name });
  }
  return [...out.values()];
}"""


class StravaSite(Site):
    name, domain = "strava", "strava.com"
    visible_js = "() => (" + _ST_ROWS + ")().map(r => r.id)"

    def rows(self, page) -> list[Account]:
        return [Account(r["id"], r["name"], f"https://www.strava.com/athletes/{r['id']}")
                for r in page.evaluate(_ST_ROWS) if r["id"] != self.owner]

    def read(self, page) -> None:
        self.open(page, "https://www.strava.com/dashboard")
        link = page.query_selector('a[data-testid="following-stat"], a[href*="/follows?type=following"]')
        m = re.search(r"/athletes/(\d+)/", (link.get_attribute("href") if link else "") or "")
        if not m:
            raise LoginNeeded("strava.com/dashboard (no signed-in athlete)")
        self.owner = m.group(1)
        section = Section("following", expected=count_of(link.inner_text()))
        self.sections.append(section)
        for n in range(1, 200):  # the list comes in numbered pages
            self.open(page, f"https://www.strava.com/athletes/{self.owner}/follows?type=following&page={n}")
            before = len(section.accounts)
            self.harvest(page, section)
            if len(section.accounts) == before or len(section.accounts) >= MAX_ACCOUNTS \
                    or (section.expected and len(section.accounts) >= section.expected):
                break


SITES = {s.name: s for s in (XSite, InstagramSite, LinkedInSite, StravaSite)}


def _merged(site: Site) -> list[Account]:
    """One row per account: a LinkedIn connection is usually also in "people followed"."""
    out: dict[str, Account] = {}
    for s in site.sections:
        for key, a in s.accounts.items():
            out.setdefault(f"{a.kind}:{key}", a)
    return list(out.values())[:MAX_ACCOUNTS]


def run(cfg: Config, name: str, dry_run: bool) -> int:
    """Names go to the dry-run file and the server, never to worker.log."""
    site = SITES[name]()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = cfg.logs_dir / "snapshots" / f"following-{name}-{stamp}"
    label = f"following {name}"
    try:
        with open_profile(cfg, headless=True) as context:
            page = context.pages[0] if context.pages else context.new_page()
            block_notifications(context, page)
            site.watch(page)
            if dry_run:
                folder.mkdir(parents=True, exist_ok=True)
                site.capture = _Capture(page, folder, site.visible_js, site.domain, need=3)
            try:
                site.read(page)
            finally:
                if dry_run:
                    _snapshot(page, site, folder)
    except WrongUser as e:
        print(f"Can't open the profile: {e}")
        return 1
    except ProfileBusy:
        print(f"{label}: the worker is collecting right now; try again in a few minutes.")
        return 8
    except LoginNeeded as e:
        print(f"{label}: LOGIN NEEDED (landed on {e}). Stopped. Run login again as relay.")
        return 3
    except RateLimited as e:
        print(f"{label}: RATE LIMITED ({e}). Stopped; wait at least 6 hours.")
        return 4

    accounts = _merged(site)
    for s in site.sections:
        print(f"{label}: {s.report()}")
    if len(site.sections) > 1:
        print(f"{label}: {len(accounts)} different accounts in all")
    if len(accounts) >= MAX_ACCOUNTS:
        print(f"{label}: stopped at the {MAX_ACCOUNTS} cap")
    if dry_run:
        out = cfg.logs_dir / "dryrun" / f"following-{name}-{stamp}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps([asdict(a) for a in accounts], ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  nothing sent; list in {out}")
        return 0 if accounts else 5
    if not accounts:
        print(f"{label}: nothing read, nothing sent")
        return 5
    return _send(cfg, name, accounts, label)


def _snapshot(page, site: Site, folder: Path) -> None:
    try:
        site.capture.report()
        (folder / "page-url.txt").write_text(page.url, encoding="utf-8")
        (folder / "page.html").write_text(page.content(), encoding="utf-8")
        page.screenshot(path=str(folder / "page.png"))
    except Exception:
        pass  # diagnostics only; never mask the real result


def _send(cfg: Config, name: str, accounts: list[Account], label: str) -> int:
    from .server import ServerError, TokenUnavailable, WorkerAPI

    try:
        with WorkerAPI(cfg) as api:
            out = api.send_following(name, [asdict(a) for a in accounts])
    except (ServerError, TokenUnavailable) as e:
        print(f"{label}: couldn't send: {e}")
        return 7
    print(f"{label}: sent {out['received']}; the server now has {out['total']}")
    return 0
