// k6 load test for the Enter Data service.
//
// Three scenarios from the Project 2 handout, picked with -e PROFILE=...
//   low         baseline: steady low traffic, expect 1 replica
//   increasing  traffic ramps up and holds, expect scale-out
//   decreasing  starts high, drops to low and holds, expect scale-in
//   full        all three back to back in one run (best for the demo and the charts)
//
// Example (PowerShell; use export / inline vars in bash):
//   $env:K6_WEB_DASHBOARD="true"; $env:K6_WEB_DASHBOARD_EXPORT="results/full-report.html"
//   k6 run -e BASE_URL=http://<enter-data EXTERNAL-IP> -e USERNAME=demo -e PASSWORD=<pw> `
//          -e PROFILE=full --out csv=results/full.csv --summary-export=results/full-summary.json `
//          loadtest/k6/load.js
//
// Traffic is defined as requests per second (arrival rate), not "users", so the load
// stays the same no matter how fast the server answers. If the server can't keep up,
// k6 reports it as dropped_iterations instead of quietly sending less.
//
// Tunables (all optional): LOW_RPS (default 20), PEAK_RPS (default 300), RAMP (default 5m),
// HOLD (default 4m). Writes real rows to MySQL.

import http from 'k6/http';
import { check } from 'k6';

const BASE = (__ENV.BASE_URL || 'http://localhost:8081').replace(/\/$/, '');
const PROFILE = __ENV.PROFILE || 'low';
const LOW = Number(__ENV.LOW_RPS || 20);
const PEAK = Number(__ENV.PEAK_RPS || 300);
const RAMP = __ENV.RAMP || '5m';
const HOLD = __ENV.HOLD || '4m';

// Each profile is a list of stages for k6's ramping-arrival-rate executor.
// "target" is requests per second at the end of the stage.
const PROFILES = {
  low: [
    { duration: '30s', target: LOW },
    { duration: '4m', target: LOW },
  ],
  increasing: [
    { duration: '30s', target: LOW },
    { duration: '1m', target: LOW },
    { duration: RAMP, target: PEAK }, // gradual increase: watch replicas climb
    { duration: HOLD, target: PEAK }, // hold at peak: replicas settle
  ],
  decreasing: [
    { duration: '1m', target: PEAK }, // quick climb so there is something to scale in from
    { duration: '3m', target: PEAK },
    { duration: '2m', target: LOW }, // drop
    { duration: '6m', target: LOW }, // hold low: replicas fall back to the minimum
  ],
  full: [
    { duration: '30s', target: LOW }, // 1. low demand (baseline)
    { duration: '3m', target: LOW },
    { duration: RAMP, target: PEAK }, // 2. increasing demand
    { duration: HOLD, target: PEAK },
    { duration: '2m', target: LOW }, // 3. decreasing demand
    { duration: '6m', target: LOW },
  ],
};

if (!PROFILES[PROFILE]) {
  throw new Error(`Unknown PROFILE "${PROFILE}". Use one of: ${Object.keys(PROFILES).join(', ')}`);
}

export const options = {
  scenarios: {
    [PROFILE]: {
      executor: 'ramping-arrival-rate',
      startRate: 1,
      timeUnit: '1s',
      preAllocatedVUs: 50,
      maxVUs: 600, // enough in-flight requests to keep the rate even when responses slow down
      stages: PROFILES[PROFILE],
    },
  },
  // Reported in the summary; they do not stop the test.
  thresholds: {
    http_req_failed: [{ threshold: 'rate<0.01', abortOnFail: false }],
    'http_req_duration{name:POST /api/data}': ['p(95)<500'],
  },
  summaryTrendStats: ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
};

// Runs once before the test: log in and share the session cookie with every VU.
// (The same as one browser session sending lots of data.)
export function setup() {
  if (!__ENV.USERNAME || !__ENV.PASSWORD) {
    throw new Error('Set -e USERNAME=... -e PASSWORD=... (the SEED_USERNAME / SEED_PASSWORD from .env)');
  }
  const res = http.post(
    `${BASE}/api/login`,
    JSON.stringify({ username: __ENV.USERNAME, password: __ENV.PASSWORD }),
    { headers: { 'Content-Type': 'application/json' }, tags: { name: 'POST /api/login' } },
  );
  if (res.status !== 200 || !res.cookies.token || !res.cookies.token.length) {
    throw new Error(`Login failed with HTTP ${res.status}. Check BASE_URL and credentials.`);
  }
  return { token: res.cookies.token[0].value };
}

export default function (data) {
  const params = {
    headers: { 'Content-Type': 'application/json', Cookie: `token=${data.token}` },
    timeout: '10s',
  };

  // 80% writes, 20% reads of the user's latest entries: roughly what the Enter Data page does.
  if (Math.random() < 0.8) {
    const value = Math.round(Math.random() * 100000) / 100;
    const res = http.post(`${BASE}/api/data`, JSON.stringify({ value }), {
      ...params,
      tags: { name: 'POST /api/data' },
    });
    check(res, { 'stored (201)': (r) => r.status === 201 });
  } else {
    const res = http.get(`${BASE}/api/data/recent`, { ...params, tags: { name: 'GET /api/data/recent' } });
    check(res, { 'recent (200)': (r) => r.status === 200 });
  }
}
