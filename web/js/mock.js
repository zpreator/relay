// Simulation data so the UI works before the backend exists.
// All people, handles, outlets and headlines here are fictional.

const ago = (min) => new Date(Date.now() - min * 60000).toISOString();
const ahead = (min) => new Date(Date.now() + min * 60000).toISOString();

function rng(seed) {
  let s = (seed * 2654435761) >>> 0 || 1;
  return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296);
}

/** Wireframe "vector display" placeholder image. */
export function wire(seed, w = 640, h = 400, label = '') {
  const r = rng(seed);
  const g = '#3dff6e';
  const f = (n) => n.toFixed(1);
  let p = `<rect width="${w}" height="${h}" fill="#020702"/>`;
  for (let i = 0; i < 46; i++) {
    p += `<circle cx="${f(r() * w)}" cy="${f(r() * h * 0.55)}" r="${f(r() * 1.3 + 0.3)}" fill="${g}" opacity="${f(r() * 0.6 + 0.2)}"/>`;
  }
  const hz = h * 0.6;
  const cx = w * (0.2 + r() * 0.6);
  const cy = hz * (0.32 + r() * 0.25);
  const R = Math.min(w, h) * (0.12 + r() * 0.12);
  p += `<g fill="none" stroke="${g}" stroke-width="1.3">`;
  p += `<circle cx="${f(cx)}" cy="${f(cy)}" r="${f(R)}"/>`;
  for (const k of [-0.66, -0.33, 0, 0.33, 0.66]) {
    p += `<ellipse cx="${f(cx)}" cy="${f(cy + k * R)}" rx="${f(R * Math.sqrt(1 - k * k))}" ry="${f(R * 0.13)}" opacity=".6"/>`;
  }
  for (const k of [0.35, 0.7]) p += `<ellipse cx="${f(cx)}" cy="${f(cy)}" rx="${f(R * k)}" ry="${f(R)}" opacity=".6"/>`;
  if (r() > 0.5) p += `<ellipse cx="${f(cx)}" cy="${f(cy)}" rx="${f(R * 1.7)}" ry="${f(R * 0.32)}" transform="rotate(-14 ${f(cx)} ${f(cy)})" opacity=".8"/>`;
  // ridge line
  let ridge = `M0 ${f(hz)}`;
  for (let x = 0; x <= w; x += w / 24) ridge += ` L${f(x)} ${f(hz - r() * h * 0.09)}`;
  p += `<path d="${ridge} L${w} ${f(hz)}" opacity=".9"/>`;
  // perspective floor
  for (let i = 0; i <= 20; i++) p += `<line x1="${f(w / 2)}" y1="${f(hz)}" x2="${f((i / 20) * w * 3 - w)}" y2="${h}" opacity=".45"/>`;
  for (let i = 1; i <= 9; i++) { const y = hz + (h - hz) * (i / 9) ** 2; p += `<line x1="0" y1="${f(y)}" x2="${w}" y2="${f(y)}" opacity=".45"/>`; }
  p += '</g>';
  if (label) p += `<text x="14" y="${h - 14}" fill="${g}" font-family="monospace" font-size="${Math.round(h / 22)}" letter-spacing="2">${label}</text>`;
  return `data:image/svg+xml;utf8,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}">${p}</svg>`)}`;
}
const img = (seed, label, w, h) => ({ type: 'image', url: wire(seed, w, h, label), alt: 'Placeholder image' });
const shortPoster = (seed, label) => ({ type: 'image', url: wire(seed, 360, 640, label), poster: wire(seed, 360, 640, label) });

const ITEMS = [
  {
    id: 'g1', kind: 'goal', source: 'relay', tabs: ['mixed', 'personal'], posted_at: ago(10),
    title: 'Behind on your weekly run goal: 8.4 of 25 km', text: '16.6 km to go with 3 days left. A 5.5 km run today gets you back on pace.',
    goal: { sport: 'run', period: 'week', target_km: 25, done_km: 8.4, expected_km: 14.3, remaining_km: 16.6, days_left: 3, suggest_km: 5.5 },
  },
  {
    id: 'st1', kind: 'post', source: 'strava', tabs: ['mixed', 'personal'], posted_at: ago(130),
    author: { name: 'Sam Ortiz', handle: 'samortiz' }, title: 'Snow on the ridge, finally', url: 'https://www.strava.com/',
    media: [{ type: 'image', role: 'map', url: wire(71, 1088, 436, 'ROUTE') }, img(72, 'RIDGE_01')],
    metrics: { location: 'Provo, Utah', highlight: true, sport: 'run', distance_m: 10120, moving_s: 2875, elev_m: 64, likes: 12 },
  },
  {
    id: 'b1', kind: 'brief', source: 'wire', tabs: ['mixed', 'news'], posted_at: ago(150),
    brief: {
      sections: [
        { heading: 'TOP STORIES', bullets: [
          'Offshore M6.1 quake: no tsunami warning, minor damage reported along the coast.',
          'Stopgap funding bill passes, pushing the shutdown deadline to late January.',
          'Wildfire containment reaches 70% as winds ease; evacuation orders partly lifted.',
        ] },
        { heading: 'TECH', bullets: [
          'New sparse mixture-of-depths paper claims ~40% less compute at equal long-context quality.',
          'US East cloud outage lasted 2h51m; root cause attributed to a config push.',
        ] },
        { heading: 'SPORTS', bullets: ['Comets trail Harbor Kings by 3 late in the 4th (live).'] },
        { heading: 'PEOPLE', bullets: ['Jordan got engaged. Mike started a new role at Northwind Robotics.'] },
      ],
      footer: 'Compiled from 412 signals across 38 sources. 212 low-quality posts filtered.',
    },
  },
  {
    id: 'e1', kind: 'event', source: 'instagram', tabs: ['mixed', 'personal'], posted_at: ago(95),
    author: { name: 'Jordan Reyes', handle: '@jordan.reyes' }, event: { label: 'ENGAGEMENT' },
    text: 'She said yes!! 💍 Thank you all for the love. More photos soon.',
    media: [img(11, 'IMG_2231')], metrics: { likes: 214, comments: 58 },
    llm: { why: 'Close friend · life event detected' },
  },
  {
    id: 'c1', kind: 'cluster', source: 'wire', tabs: ['mixed', 'news'], posted_at: ago(22),
    title: 'M6.1 earthquake strikes offshore; no tsunami warning issued',
    cluster: { breaking: true, sources: [
      { name: 'WIRE A', headline: 'Strong quake rattles coastal towns, no tsunami threat', url: 'https://example.com/a' },
      { name: 'WIRE B', headline: 'Magnitude 6.1 earthquake recorded 40 km offshore', url: 'https://example.com/b' },
      { name: 'PUBLIC RADIO', headline: 'What we know about this morning’s earthquake', url: 'https://example.com/c' },
      { name: 'GEO SURVEY', headline: 'Event page: M6.1, depth 18 km', url: 'https://example.com/d' },
      { name: 'LOCAL 7', headline: 'Residents report shaking, minor damage downtown', url: 'https://example.com/e' },
      { name: 'DAILY POST', headline: 'Aftershocks expected over the coming days', url: 'https://example.com/f' },
    ] },
    llm: { summary: 'A magnitude 6.1 quake struck about 40 km offshore at a depth of 18 km. Officials say there is no tsunami threat; early reports describe broken windows and brief power cuts, with no serious injuries so far.', why: 'Breaking · 6 sources agree' },
  },
  { id: 's1', kind: 'short', source: 'tiktok', tabs: ['mixed', 'shorts'], posted_at: ago(60), author: { name: 'Cozy Cabin Chef', handle: '@cozycabinchef' }, text: 'One-pan cast iron gnocchi in 12 minutes. No, you don’t need to boil them first.', media: [shortPoster(21, 'COZYCABINCHEF')], llm: { why: 'Followed creator' } },
  { id: 's2', kind: 'short', source: 'youtube', tabs: ['mixed', 'shorts'], posted_at: ago(130), author: { name: 'Circuit Snack', handle: '@circuitsnack' }, text: 'Why your 3D printer’s stepper motors sing (and how to make them stop).', media: [shortPoster(22, 'CIRCUITSNACK')], llm: { why: 'Matches: hardware, making' } },
  { id: 's3', kind: 'short', source: 'tiktok', tabs: ['mixed', 'shorts'], posted_at: ago(200), author: { name: 'Pocket Physics', handle: '@pocketphysics' }, text: 'Dropping a slinky in slow motion: the bottom doesn’t move until the wave arrives.', media: [shortPoster(23, 'POCKETPHYSICS')] },
  { id: 's4', kind: 'short', source: 'youtube', tabs: ['mixed', 'shorts'], posted_at: ago(260), author: { name: 'Urban Hike', handle: '@urbanhike' }, text: 'The abandoned rail tunnel under the old city, mapped with a phone LiDAR.', media: [shortPoster(24, 'URBANHIKE')], discovery: true },
  {
    id: 't1', kind: 'post', source: 'arxiv', tabs: ['mixed', 'tech'], posted_at: ago(300), discovery: true,
    author: { name: 'cs.LG' }, url: 'https://arxiv.org/',
    title: 'Sparse Mixture-of-Depths: adaptive compute for long-context transformers',
    llm: { quality: 5, summary: 'Routes each token through a learned subset of layers, skipping computation for "easy" tokens. Reports ~40% fewer FLOPs at matched perplexity on 128k-token contexts, with code released.', why: 'Matches: efficient inference, long context. Cited by 3 people you follow.' },
  },
  {
    id: 'sp1', kind: 'score', source: 'espn', tabs: ['mixed', 'sports'], posted_at: ago(3),
    score: { league: 'PRO BASKETBALL', status: 'live', period: 'Q4 · 4:12', away: { name: 'SALT CITY COMETS', score: 88, record: '9-7' }, home: { name: 'HARBOR KINGS', score: 91, record: '11-5' } },
    llm: { why: 'Your team' },
  },
  {
    id: 'x7', kind: 'post', source: 'x', tabs: ['mixed', 'tech'], posted_at: ago(75),
    author: { name: 'Kai Moreno', handle: '@kaimakesthings' }, url: 'https://x.com/',
    text: 'Spent the weekend benchmarking local models on a single 24GB card.\n\nSurprising part: the 8-bit quant of the mid-size model beat the 4-bit quant of the big one on every coding eval I ran, and it was 2x faster. Bigger isn’t free when it doesn’t fit.\n\nFull numbers in the video on Thursday.',
    media: [img(31, 'BENCH_RIG.JPG')], metrics: { likes: 4800, comments: 312, reposts: 640 },
    llm: { quality: 4, why: 'Followed · matches: local LLMs, GPU' },
  },
  {
    id: 't3', kind: 'post', source: 'linkedin', tabs: ['mixed', 'tech'], posted_at: ago(340), discovery: true,
    author: { name: 'Dana Whitfield', handle: 'Principal Applied Scientist' }, url: 'https://www.linkedin.com/',
    text: 'Eval leakage is quietly inflating a lot of the benchmark numbers you see posted here. We found it in our own pipeline last quarter, and the fix was less obvious than “dedupe the test set.”\n\nWhat happened: our fine-tuning mix included a scraped Q&A corpus. Nobody copied test items directly, but roughly 6% of the test questions had paraphrased near-duplicates in that corpus, often with the answer in the same sentence.\n\nExact-match dedupe caught almost none of it. What worked: embedding every test item, retrieving the top-20 neighbours from the training mix, and having a second model judge “would seeing this leak the answer?” That flagged 1,900 training examples.\n\nAfter removing them, our headline score dropped 4.1 points. The model didn’t get worse; our measurement got honest.\n\nIf you publish numbers, publish your decontamination method next to them.',
    metrics: { likes: 2100, comments: 186 },
    llm: { quality: 5, summary: 'Paraphrased test items in a scraped fine-tuning corpus inflated eval scores by ~4 points. Exact-match dedupe missed them; embedding retrieval plus an LLM judge found 1,900 leaking examples.', why: 'Substantive technical post. Passed the slop filter (top 3% of LinkedIn today).' },
  },
  {
    id: 'c2', kind: 'cluster', source: 'wire', tabs: ['mixed', 'news'], posted_at: ago(240),
    title: 'Stopgap funding bill passes, averting shutdown through late January',
    media: [img(41, 'CAPITOL_WIDE')],
    cluster: { sources: [
      { name: 'WIRE A', headline: 'Lawmakers pass short-term spending bill', url: 'https://example.com/g' },
      { name: 'WIRE B', headline: 'Shutdown averted with hours to spare', url: 'https://example.com/h' },
      { name: 'PUBLIC RADIO', headline: 'What’s in, and out of, the stopgap bill', url: 'https://example.com/i' },
      { name: 'POLICY DESK', headline: 'The fights that were punted to January', url: 'https://example.com/j' },
    ] },
    llm: { summary: 'The bill extends current funding levels for seven weeks and includes disaster aid; the larger budget disputes were deferred.', why: 'Major national story · balanced across 4 outlets' },
  },
  {
    id: 'e2', kind: 'event', source: 'linkedin', tabs: ['mixed', 'personal'], posted_at: ago(500),
    author: { name: 'Mike Lawson', handle: 'Staff ML Engineer' }, event: { label: 'NEW ROLE' },
    text: 'Started a new position as Staff ML Engineer at Northwind Robotics.',
    llm: { why: 'Former coworker · job change' },
  },
  {
    id: 't4', kind: 'post', source: 'hn', tabs: ['mixed', 'tech'], posted_at: ago(420), discovery: true,
    author: { name: 'news.ycombinator.com' }, url: 'https://news.ycombinator.com/',
    title: 'Show HN: I trained a 300M-parameter model on my gaming PC in four days',
    metrics: { score: 812, comments: 214 },
    llm: { quality: 4, summary: 'Write-up of training a small language model on a single consumer GPU: data pipeline, mixed precision settings, and what failed. Top comments discuss data quality over parameter count.', why: 'Matches: training on consumer hardware' },
  },
  {
    id: 'p3', kind: 'post', source: 'instagram', tabs: ['mixed', 'personal'], posted_at: ago(700),
    author: { name: 'Carol Bennett', handle: '@carol.b.photos' },
    text: 'Lake weekend with the whole crew ☀️ Same dock, 25 years running.',
    media: [img(51, 'DSC_0412'), img(52, 'DSC_0419'), img(53, 'DSC_0433')], metrics: { likes: 96, comments: 14 },
    llm: { why: 'Family' },
  },
  {
    id: 'sp3', kind: 'post', source: 'rss', tabs: ['mixed', 'sports'], posted_at: ago(900),
    author: { name: 'Comets Beat' }, url: 'https://example.com/sports/rookie',
    title: 'Comets rookie guard pours in career-high 34 in road win',
    llm: { summary: 'The rookie shot 7-of-11 from three as the Comets snapped a three-game skid. The coach called it “the night he stopped thinking.”', why: 'Your team' },
  },
  {
    id: 't5', kind: 'post', source: 'reddit', tabs: ['mixed', 'tech'], posted_at: ago(560), discovery: true,
    author: { name: 'r/LocalLLaMA', handle: 'u/quant_goblin' }, url: 'https://www.reddit.com/',
    title: '4-bit vs 8-bit on 24GB cards: I ran 40 evals so you don’t have to',
    text: 'TL;DR: below ~30B params, 8-bit is worth the VRAM. Above that, 4-bit with a good calibration set closes most of the gap. Spreadsheet and scripts in the comments.',
    metrics: { score: 1400, comments: 233 },
    llm: { quality: 4, why: 'Matches: local LLMs · relevant to your Windows GPU box' },
  },
  {
    id: 'c3', kind: 'cluster', source: 'wire', tabs: ['mixed', 'news', 'tech'], posted_at: ago(610),
    title: 'Cloud outage disrupts apps across a major US East region for nearly three hours',
    cluster: { sources: [
      { name: 'TECH DAILY', headline: 'Outage takes down payments, streaming apps', url: 'https://example.com/k' },
      { name: 'STATUS PAGE', headline: 'Incident report: elevated error rates', url: 'https://example.com/l' },
      { name: 'WIRE A', headline: 'Major cloud provider restores service', url: 'https://example.com/m' },
    ] },
    llm: { summary: 'A faulty configuration push to internal networking caused cascading failures for 2h51m. The provider says a staged rollout control was bypassed.', why: 'Tech + news overlap' },
  },
  {
    id: 'x16', kind: 'post', source: 'x', tabs: ['mixed', 'tech'], posted_at: ago(820),
    author: { name: 'Dr. Lena Okafor', handle: '@lenaokafor' }, url: 'https://x.com/',
    text: 'New paper out today: small models can learn to check their own math if you train the verifier and the solver together. 1.5B solver + verifier matches a 7B solver alone on our benchmarks. Thread below 🧵',
    metrics: { likes: 9100, comments: 402, reposts: 1900 },
    llm: { quality: 5, why: 'Followed · noteworthy researcher' },
  },
  {
    id: 'p4', kind: 'post', source: 'instagram', tabs: ['mixed', 'personal'], posted_at: ago(1000),
    author: { name: 'Tess Morgan', handle: '@tess.m' },
    text: 'First day of kindergarten!! 🎒 He walked in without looking back. I did not do as well.',
    media: [img(61, 'IMG_8812')], metrics: { likes: 143, comments: 37 },
    llm: { why: 'Cousin · milestone' },
  },
  {
    id: 't7', kind: 'post', source: 'bluesky', tabs: ['mixed', 'tech'], posted_at: ago(1100), discovery: true,
    author: { name: 'Rui Tanaka', handle: '@rui.bsky.social' }, url: 'https://bsky.app/',
    text: 'A take I keep coming back to: most “agent” failures I debug are retrieval failures in disguise. The model reasoned fine. It reasoned about the wrong document.',
    metrics: { likes: 870, comments: 64 },
    llm: { quality: 4, why: 'Discovery · matches: RAG, agents' },
  },
  {
    id: 't8', kind: 'post', source: 'rss', tabs: ['mixed', 'tech'], posted_at: ago(1300),
    author: { name: 'Gradient Notes' }, url: 'https://example.com/kv-cache',
    title: 'A visual guide to KV caching (and why your context window costs what it does)',
    llm: { quality: 5, summary: 'Diagrams of attention with and without a KV cache, memory math for common model sizes, and how paged attention avoids fragmentation.', why: 'Long-read · matches: inference internals' },
  },
  {
    id: 'sp2', kind: 'score', source: 'espn', tabs: ['mixed', 'sports'], posted_at: ago(1400),
    score: { league: 'COLLEGE FOOTBALL', status: 'final', away: { name: 'RIDGELINE', score: 24, record: '8-3' }, home: { name: 'PRAIRIE STATE', score: 17, record: '6-5' } },
    text: 'Ridgeline clinches a bowl spot with a fourth-quarter pick-six.',
  },
  {
    id: 'x21', kind: 'post', source: 'x', tabs: ['sports'], posted_at: ago(45),
    author: { name: 'Hoops Ledger', handle: '@hoopsledger' }, url: 'https://x.com/',
    text: 'Comets starting five unchanged tonight. Rookie guard is listed as probable with an ankle sprain but went through full shootaround.',
    metrics: { likes: 1200, comments: 88 },
  },
  {
    id: 'x26', kind: 'post', source: 'x', tabs: ['mixed', 'personal'], posted_at: ago(1500),
    author: { name: 'Sam Ortiz', handle: '@samortiz' }, url: 'https://x.com/',
    text: 'Ran my first half marathon this morning. Legs are gone. Worth it. 1:58:41.',
    metrics: { likes: 64, comments: 19 },
    llm: { why: 'Friend · milestone' },
  },
  {
    id: 'n22', kind: 'post', source: 'rss', tabs: ['news'], posted_at: ago(1600),
    author: { name: 'The Long Read' }, url: 'https://example.com/bus',
    title: 'The quiet comeback of the city bus',
    media: [img(71, 'ROUTE_12', 640, 360)],
    llm: { quality: 4, summary: 'Cities that redrew their bus networks around frequency rather than coverage saw ridership recover faster than rail. Three case studies and the trade-offs they made.', why: 'Long-read · matches: cities, infrastructure' },
  },
  {
    id: 'c4', kind: 'cluster', source: 'wire', tabs: ['news'], posted_at: ago(1700),
    title: 'Wildfire containment reaches 70% as winds ease',
    cluster: { sources: [
      { name: 'WIRE A', headline: 'Crews gain ground on mountain fire', url: 'https://example.com/n' },
      { name: 'LOCAL 7', headline: 'Some evacuation orders lifted', url: 'https://example.com/o' },
    ] },
    llm: { summary: 'Lower winds let crews strengthen containment lines; about 2,000 residents can return home today.' },
  },
  { id: 's5', kind: 'short', source: 'tiktok', tabs: ['shorts'], posted_at: ago(320), author: { name: 'Moonlit Mechanic', handle: '@moonlitmechanic' }, text: 'Restoring a 1978 pickup’s dashboard gauges, part 6: the fuel gauge finally moves.', media: [shortPoster(25, 'MOONLITMECHANIC')] },
  { id: 's6', kind: 'short', source: 'youtube', tabs: ['shorts'], posted_at: ago(380), author: { name: 'Pixel Pantry', handle: '@pixel.pantry' }, text: 'Every pixel-art sprite in this game was drawn on a 16-color palette. Here’s why.', media: [shortPoster(26, 'PIXEL.PANTRY')], discovery: true },
  { id: 's7', kind: 'short', source: 'tiktok', tabs: ['shorts'], posted_at: ago(450), author: { name: 'Lazy River Lab', handle: '@lazyriver.lab' }, text: 'Building a self-watering planter from a 5-gallon bucket and a $4 float valve.', media: [shortPoster(27, 'LAZYRIVER.LAB')] },
  { id: 's8', kind: 'short', source: 'youtube', tabs: ['shorts'], posted_at: ago(520), author: { name: 'Stringtheory Dog', handle: '@stringtheorydog' }, text: 'He learned to ring the bell for walks. Then he learned to ring it for everything.', media: [shortPoster(28, 'STRINGTHEORYDOG')] },
];

const delay = (ms) => new Promise((r) => setTimeout(r, ms));

export async function feed(tab, cursor, limit = 8, { source, heads } = {}) {
  await delay(220);
  const all = ITEMS.filter((i) => i.tabs.includes(tab));
  const posts = all.filter((i) => i.kind !== 'short');
  const list = source ? posts.filter((i) => i.source === source) : all;
  const start = Number(cursor) || 0;
  const items = list.slice(start, start + limit);
  const next = start + limit < list.length ? String(start + limit) : null;
  const sources = heads && [...new Set(posts.map((i) => i.source))].map((s) => {
    const own = posts.filter((i) => i.source === s);
    return { source: s, count: own.length, items: own.slice(0, heads), next_cursor: own.length > heads ? String(heads) : null };
  });
  return { items, next_cursor: next, ...(sources ? { sources } : {}) };
}

export async function items(ids) {
  await delay(80);
  return { items: ITEMS.filter((i) => ids.includes(i.id)) };
}

export async function item(id) {
  await delay(120);
  const it = ITEMS.find((i) => i.id === id);
  if (!it) throw new Error('not found');
  return {
    ...it,
    comments_available: ['hn', 'reddit'].includes(it.source),
    topics: [{ id: 1, label: 'Local LLMs', category: 'AI', state: 'follow' }, { id: 2, label: 'Model evaluation', category: 'AI', state: 'neutral' }],
    article: it.source === 'hn' || it.source === 'rss'
      ? 'This is simulated article text, standing in for the readable version of the linked page.\nIn live mode the server fetches the article, strips navigation and ads, and keeps the text so it reads here.\nLong articles show their reading time in the header above.'
      : null,
  };
}

export async function comments() {
  await delay(150);
  return {
    total: 4,
    url: 'https://news.ycombinator.com/',
    comments: [
      { id: 'c1', author: 'kernel_panic', depth: 0, posted_at: ago(300), text: 'The data pipeline section is the real gem here. Most of the gains came from deduplication.' },
      { id: 'c2', author: 'quant_goblin', score: 41, depth: 1, posted_at: ago(250), text: 'Agreed. I saw the same thing training on a 24GB card: cleaner data beat a bigger model.' },
      { id: 'c4', author: 'kernel_panic', score: 12, depth: 2, posted_at: ago(240), text: 'Same card here. Dedupe first, always.' },
      { id: 'c3', author: 'lurker42', depth: 0, posted_at: ago(200), text: 'Write-up with numbers: https://example.com/numbers' },
    ],
  };
}

let mockPrefs = {
  mix: { x: 1, instagram: 1, linkedin: 1, reddit: 1, strava: 1, hn: 1, rss: 1, espn: 1, youtube: 1, tiktok: 1 },
  discovery: { topic: 0.7, other: 0.2 },
  people: { x: ['samortiz'], instagram: ['jordan.reyes', 'carol.b.photos'], linkedin: [], strava: [], reddit: [] },
  subreddits: ['localllama', 'machinelearning'],
  goals: [{ sport: 'run', period: 'week', km: 25 }],
};
export async function settings() { await delay(80); return structuredClone(mockPrefs); }
export async function saveSettings(body) { await delay(80); mockPrefs = { ...mockPrefs, ...body }; return structuredClone(mockPrefs); }
export async function topics() {
  await delay(100);
  const t = (id, label, seen, kept, state = 'neutral') => ({ id, label, seen, kept, posts: seen + 3, state });
  return {
    days: 30, tagger: true, untagged: 12,
    categories: [
      { category: 'AI', seen: 142, kept: 19, posts: 180, topics: [t(1, 'Local LLMs', 61, 11, 'follow'), t(2, 'Model evaluation', 40, 6), t(3, 'AI policy', 41, 2)] },
      { category: 'Hockey', seen: 58, kept: 9, posts: 70, topics: [t(4, 'Utah Mammoth', 44, 8, 'follow'), t(5, 'NHL trades', 14, 1)] },
      { category: 'Politics', seen: 51, kept: 0, posts: 66, topics: [t(6, 'US Congress', 30, 0), t(7, 'Celebrity feuds', 21, 0, 'avoid')] },
      { category: 'Running', seen: 12, kept: 4, posts: 15, topics: [t(8, 'Marathon training', 12, 4)] },
    ],
  };
}

export async function status() {
  await delay(120);
  return {
    next_sweep: ahead(18),
    priority: '2 PERSONAL EVENTS',
    collectors: [
      { id: 'cachecow', name: 'CACHECOW', node: 'SRV', last_run: ago(2), items_24h: 37, state: 'ok' },
      { id: 'reddit', name: 'REDDIT', node: 'SRV', last_run: ago(5), items_24h: 214, state: 'ok' },
      { id: 'hn', name: 'HACKER NEWS', node: 'SRV', last_run: ago(5), items_24h: 96, state: 'ok' },
      { id: 'rss', name: 'RSS / NEWS', node: 'SRV', last_run: ago(12), items_24h: 341, state: 'ok' },
      { id: 'bluesky', name: 'BLUESKY', node: 'SRV', last_run: ago(9), items_24h: 188, state: 'ok' },
      { id: 'instagram', name: 'INSTAGRAM', node: 'WIN', last_run: ago(72), items_24h: 64, state: 'ok' },
      { id: 'x', name: 'X', node: 'WIN', last_run: ago(430), items_24h: 0, state: 'stale' },
      { id: 'linkedin', name: 'LINKEDIN', node: 'WIN', last_run: ago(540), items_24h: 22, state: 'ok' },
    ],
    worker: { node: 'WINDOWS GPU', state: 'paused', note: 'GAME DETECTED', queue: 143 },
  };
}
