import http from 'k6/http';
import { check, sleep } from 'k6';

export const options = {
  vus: Number(__ENV.CLIENTS || 10),
  duration: __ENV.DURATION || '105s',
  thresholds: {
    http_req_failed: ['rate<0.01'],
    http_req_duration: ['p(95)<1500'],
    checks: ['rate>0.99'],
    http_reqs: ['count>100'],
  },
};

export default function () {
  const r = http.get(__ENV.ORIGIN + '/api/tour', { timeout: '5s' });
  check(r, { 'correct route length': response =>
    response.status === 200 && response.json('distance') === 16156 });
  sleep(0.02);
}

export function handleSummary(data) {
  const m = data.metrics;
  const result = {
    requests: m.http_reqs.values.count,
    rate: m.http_reqs.values.rate,
    p95ms: m.http_req_duration.values['p(95)'],
    errors: m.http_req_failed.values.rate,
    correct: m.checks.values.rate,
  };
  const output = JSON.stringify(result);
  return { stdout: output + '\n', '.lab/k6.json': output };
}
