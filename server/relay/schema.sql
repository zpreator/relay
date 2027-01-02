-- Relay schema. Idempotent: applied at every start under an advisory lock.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS items (
  id            text PRIMARY KEY,
  collector     text NOT NULL,
  source        text NOT NULL,
  external_id   text NOT NULL,
  kind          text NOT NULL DEFAULT 'post',   -- post | short | video | event | cluster | brief | score
  tabs          text[] NOT NULL DEFAULT '{}',
  title         text,
  body          text,
  url           text,
  author_name   text,
  author_handle text,
  posted_at     timestamptz NOT NULL,
  fetched_at    timestamptz NOT NULL DEFAULT now(),
  media         jsonb NOT NULL DEFAULT '[]',
  metrics       jsonb NOT NULL DEFAULT '{}',
  discovery     boolean NOT NULL DEFAULT false,
  weight        real NOT NULL DEFAULT 1,
  llm           jsonb,                          -- set by the ranking worker
  embedding     vector,                         -- dimension fixed once the model is chosen
  lease_until   timestamptz,
  UNIQUE (source, external_id)
);
CREATE INDEX IF NOT EXISTS items_posted   ON items (posted_at DESC);
CREATE INDEX IF NOT EXISTS items_tabs     ON items USING gin (tabs);
CREATE INDEX IF NOT EXISTS items_unscored ON items (fetched_at DESC) WHERE llm IS NULL;
CREATE INDEX IF NOT EXISTS items_collector ON items (collector, fetched_at DESC);

CREATE TABLE IF NOT EXISTS seen (
  item_id text PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
  seen_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS dropped (
  item_id text PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
  at      timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS mutes (
  handle text PRIMARY KEY,
  at     timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS feedback (
  id      bigserial PRIMARY KEY,
  item_id text,
  action  text NOT NULL,
  author  text,
  at      timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS collectors (
  id        text PRIMARY KEY,
  name      text NOT NULL,
  node      text NOT NULL,                      -- SRV | WIN
  last_run  timestamptz,
  next_run  timestamptz,
  state     text NOT NULL DEFAULT 'ok',         -- ok | stale | down
  note      text,
  items_24h integer NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS worker (
  id    integer PRIMARY KEY DEFAULT 1,
  node  text,
  state text,
  note  text,
  gpu   jsonb,
  queue integer,
  at    timestamptz
);

-- 2026-12-02: reader view, excerpts and reply/quote context
ALTER TABLE items ADD COLUMN IF NOT EXISTS article    text;         -- extracted readable article text
ALTER TABLE items ADD COLUMN IF NOT EXISTS excerpt    text;         -- page description or opening lines
ALTER TABLE items ADD COLUMN IF NOT EXISTS article_at timestamptz;  -- when extraction was attempted
ALTER TABLE items ADD COLUMN IF NOT EXISTS context    jsonb;        -- [{kind: reply_to|quote, ...}]
CREATE INDEX IF NOT EXISTS items_article_todo ON items (fetched_at DESC) WHERE article_at IS NULL AND url IS NOT NULL;

-- 2026-12-26: language tag for the English-only filter (see relay/lang.py)
ALTER TABLE items ADD COLUMN IF NOT EXISTS lang text;
CREATE INDEX IF NOT EXISTS items_lang_todo ON items (fetched_at DESC) WHERE lang IS NULL;

-- 2026-12-26: topics (tagged by Claude Haiku, see relay/topics.py), settings, own activities
CREATE TABLE IF NOT EXISTS topics (
  id         serial PRIMARY KEY,
  key        text UNIQUE NOT NULL,           -- normalized label, for de-duplication
  label      text NOT NULL,
  category   text NOT NULL DEFAULT 'Misc',
  state      text NOT NULL DEFAULT 'neutral', -- neutral | follow (look for) | avoid
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS item_topics (
  item_id  text REFERENCES items(id) ON DELETE CASCADE,
  topic_id integer REFERENCES topics(id) ON DELETE CASCADE,
  PRIMARY KEY (item_id, topic_id)
);
CREATE INDEX IF NOT EXISTS item_topics_topic ON item_topics (topic_id);
CREATE TABLE IF NOT EXISTS settings (
  key   text PRIMARY KEY,
  value jsonb NOT NULL
);
ALTER TABLE items ADD COLUMN IF NOT EXISTS topics_at timestamptz;   -- when topic tagging ran
ALTER TABLE items ADD COLUMN IF NOT EXISTS own boolean NOT NULL DEFAULT false;  -- your own activity (Strava)
CREATE INDEX IF NOT EXISTS items_topics_todo ON items (fetched_at DESC) WHERE topics_at IS NULL;

-- 2027-01-01: accounts the owner follows on each platform, read by the Windows worker
CREATE TABLE IF NOT EXISTS following (
  source      text NOT NULL,
  handle      text NOT NULL,                 -- lower case, no @; the athlete id on Strava
  name        text,
  url         text,
  kind        text NOT NULL DEFAULT 'person', -- person | page (companies, clubs)
  first_seen  timestamptz NOT NULL DEFAULT now(),
  last_seen   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (source, handle)
);

-- 2027-01-01: comment threads read by the Windows worker (Reddit), flattened in reading order with a depth
CREATE TABLE IF NOT EXISTS comments (
  item_id     text PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
  total       integer NOT NULL DEFAULT 0,    -- what the site says, more than we hold on big threads
  thread      jsonb NOT NULL DEFAULT '[]',   -- [{id, author, text, score, posted_at, depth}]
  fetched_at  timestamptz NOT NULL DEFAULT now()
);
