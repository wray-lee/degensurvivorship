// Static demo shim: answers the app's /api/runs calls from the bundled saved runs
// in docs/demo/runs, so GitHub Pages can host the real UI with no Python server
// and no API key. Any other configuration returns an error pointing at the local app.
(() => {
const json = (body, status = 200) => new Response(JSON.stringify(body), {
  status, headers: {'Content-Type': 'application/json'},
});
const KEYS = ['live', 'rank', 'cohort', 'top', 'budget', 'min_volume', 'hold_days',
  'start_day', 'fee_pct', 'min_active_days', 'rebalance_days',
  'stop_loss_pct', 'take_profit_pct', 'trailing_stop_pct'];
const same = (a, b) => typeof b === 'string' ? String(a) === b
  : typeof b === 'boolean' ? Boolean(a) === b : Number(a) === Number(b);
// A disabled select is absent from FormData; a missing key keeps its bundled default.
const runMatches = (payload, settings) => same(payload.live, settings.live)
  && KEYS.every(key => payload[key] === undefined || same(payload[key], settings[key]));
const RUNS = {
  trend: {live: false, rank: 'trend', cohort: 'all', top: 5, budget: 100, min_volume: 100,
    hold_days: 14, start_day: 0, fee_pct: 0.3, min_active_days: 1, rebalance_days: 4,
    stop_loss_pct: 10, take_profit_pct: 25, trailing_stop_pct: 12},
  volume: {live: false, rank: 'volume', cohort: 'all', top: 5, budget: 100, min_volume: 100,
    hold_days: 4, start_day: 0, fee_pct: 0.3, min_active_days: 1, rebalance_days: 0,
    stop_loss_pct: 0, take_profit_pct: 0, trailing_stop_pct: 0},
  momentum: {live: false, rank: 'momentum', cohort: 'all', top: 5, budget: 100,
    min_volume: 100, hold_days: 4, start_day: 0, fee_pct: 0.3, min_active_days: 1,
    rebalance_days: 0, stop_loss_pct: 0, take_profit_pct: 0, trailing_stop_pct: 0},
  paper: {live: false, rank: 'trend', cohort: 'all', top: 5, budget: 100, min_volume: 100,
    hold_days: 14, start_day: 0, fee_pct: 0.3, min_active_days: 1, rebalance_days: 2,
    stop_loss_pct: 10, take_profit_pct: 25, trailing_stop_pct: 12},
};
let pending = null;
const realFetch = window.fetch.bind(window);

window.fetch = (url, options = {}) => {
  const path = String(url);
  if (path === '/api/runs' && options.method === 'POST') {
    const payload = JSON.parse(options.body);
    const name = Object.keys(RUNS).find(run => runMatches(payload, RUNS[run])
      && (run === 'paper') === (payload.async === 'paper'));
    if (!name) {
      pending = null;
      return Promise.resolve(json({error: 'Static demo: this configuration is not bundled. '
        + 'Pick a preset above, or run the app locally for any settings.'}, 400));
    }
    pending = {ready: false, result: null};
    fetch('runs/' + name + '.json').then(response => {
      if (!response.ok) throw new Error('missing bundled run ' + name);
      return response.json();
    }).then(data => Object.assign(pending, {result: data, ready: true}))
      .catch(() => { pending = null; });
    return Promise.resolve(json({id: 1, status_url: '/api/runs/1'}, 202));
  }
  if (path === '/api/runs/1') {
    if (!pending) return Promise.resolve(json({error: 'No run started.'}, 404));
    return Promise.resolve(pending.ready ? json(pending.result, 200)
      : json({stage: 'reading the saved run', detail: '', elapsed_s: 0}, 202));
  }
  if (path.endsWith('/cancel')) return Promise.resolve(json({cancel_requested: true}, 202));
  return realFetch(url, options);
};

const PRESETS = [
  ['Trend 14d, exits + 4d rebalance', 'trend'],
  ['Volume 4d, no exits', 'volume'],
  ['Momentum 4d, no exits', 'momentum'],
  ['Recorded paper tick (live CoinGecko)', 'paper'],
];
const IDS = {budget: 'budget', min_volume: 'min-volume', top: 'top', start_day: 'start-day',
  fee_pct: 'fee-pct', min_active_days: 'active-days', rank: 'rank', hold_days: 'hold-days',
  stop_loss_pct: 'stop-loss', take_profit_pct: 'take-profit',
  trailing_stop_pct: 'trailing-stop', rebalance_days: 'rebalance'};
const form = document.getElementById('run-form');
const setValue = (id, value) => { document.getElementById(id).value = String(value); };
const apply = settings => {
  setValue('mode', settings === RUNS.paper ? 'paper' : 'demo');
  setValue('cohort', 'all');
  for (const [key, value] of Object.entries(settings)) {
    if (key !== 'live' && key !== 'cohort') setValue(IDS[key], value);
  }
  document.getElementById('mode').dispatchEvent(new Event('change'));
};

for (const [label, name] of PRESETS) {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = label;
  button.addEventListener('click', () => {
    apply(RUNS[name]);
    form.requestSubmit();
  });
  document.getElementById('presets').append(button);
}
})();
