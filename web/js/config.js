// Frontend configuration.
// mock: true  -> use built-in simulation data (no backend needed).
// Flip to false once the API in docs/api.md is live. `?mock=1` / `?mock=0` overrides per visit.
export const CONFIG = {
  mock: false,
  pageSize: 12,
  firstPage: 24, // posts fetched with the first load
  heads: 6, // posts of every source fetched with it, so the source buttons work at once
};
