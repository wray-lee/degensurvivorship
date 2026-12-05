const form = document.getElementById('run-form');
const statusEl = document.getElementById('status');
const summary = document.getElementById('summary');
const metrics = document.getElementById('metrics');
const resultMeta = document.getElementById('result-meta');
const attrBody = document.getElementById('attr-body');
const posBody = document.getElementById('pos-body');
const uniBody = document.getElementById('uni-body');
const uniCount = document.getElementById('universe-count');
const uniFilter = document.getElementById('universe-filter');
const universeDetails = document.getElementById('universe-details');
const chartBody = document.getElementById('chart-body');
const chartCaption = document.getElementById('chart-caption');
const modeSelect = document.getElementById('mode');
const cohortSelect = document.getElementById('cohort');
const holdInput = document.getElementById('hold-days');
const modeHint = document.getElementById('mode-hint');
const button = form.querySelector('button[type="submit"]');
const SVG_NS = 'http://www.w3.org/2000/svg';
const ATTR_LABELS = {
  sol_market_usd: 'SOL market',
  pool_price_usd: 'Pool price',
  slippage_usd: 'Slippage',
  fees_usd: 'Fees',
  total_usd: 'Total',
};
let universe = [];

const money = n => (n < 0 ? '-' : '') + '$' + Math.abs(Number(n)).toFixed(2);
const compact = n => {
  const a = Math.abs(Number(n));
  if (a >= 1e9) return '$' + (n / 1e9).toFixed(2) + 'B';
  if (a >= 1e6) return '$' + (n / 1e6).toFixed(2) + 'M';
  if (a >= 1e3) return '$' + (n / 1e3).toFixed(1) + 'K';
  return '$' + Number(n).toFixed(0);
};
const pct = n => (Number(n) > 0 ? '+' : '') + Number(n).toFixed(2) + '%';
const price = n => (Number(n) === 0 ? '0' : Number(n).toPrecision(6));
const day = ts => new Date(ts * 1000).toISOString().slice(0, 10);
const statusText = s => s === 'died' ? 'died (last close)'
  : s === 'no trades at exit' ? 'no trades at exit' : 'traded';

function cell(row, tag, text, label) {
  const el = document.createElement(tag);
  if (tag === 'th') el.scope = 'row';
  el.textContent = text;
  if (label) el.dataset.label = label;
  row.append(el);
  return el;
}

function signed(el, value) {
  el.classList.add(Number(value) < 0 ? 'neg' : 'pos');
}

function renderMetrics(data) {
  metrics.replaceChildren();
  const cards = [
    ['Final equity', money(data.final_equity_usd)],
    ['Return', pct(data.return_pct)],
    ['SOL over window', pct(data.sol_return_pct)],
    ['Pools held', data.pools_selected + ' / ' + data.pools_in_universe],
    ['No trades at exit (held)', String(data.no_trades_at_exit_held)],
    ['Died in universe', String(data.dead_pools_in_universe)],
  ];
  for (const [label, value] of cards) {
    const div = document.createElement('div');
    div.className = 'metric';
    const span = document.createElement('span');
    span.textContent = label;
    const strong = document.createElement('strong');
    strong.textContent = value;
    div.append(span, strong);
    metrics.append(div);
  }
}

function renderAttribution(data) {
  attrBody.replaceChildren();
  for (const [key, value] of Object.entries(data.attribution_usd)) {
    const tr = document.createElement('tr');
    cell(tr, 'th', ATTR_LABELS[key] || key.replaceAll('_', ' '));
    const td = cell(tr, 'td', money(value), 'USD');
    signed(td, value);
    attrBody.append(tr);
  }
}

function renderPositions(data) {
  posBody.replaceChildren();
  if (!data.positions.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 7;
    td.textContent = 'No positions.';
    tr.append(td);
    posBody.append(tr);
    return;
  }
  for (const p of data.positions) {
    const tr = document.createElement('tr');
    cell(tr, 'th', p.pool);
    cell(tr, 'td', money(p.amount_usd), 'Allocated');
    cell(tr, 'td', price(p.entry), 'Entry');
    cell(tr, 'td', price(p.exit), 'Exit');
    const pnl = cell(tr, 'td', money(p.pnl_usd), 'PnL');
    signed(pnl, p.pnl_usd);
    const ret = cell(tr, 'td', pct(p.return_pct), 'Return');
    signed(ret, p.return_pct);
    cell(tr, 'td', statusText(p.status), 'Status');
    posBody.append(tr);
  }
}

function matches(pool, query) {
  return !query
    || pool.pool.toLowerCase().includes(query)
    || pool.address.toLowerCase().includes(query);
}

function renderUniverse() {
  const query = uniFilter.value.trim().toLowerCase();
  const rows = universe.filter(pool => matches(pool, query));
  uniBody.replaceChildren();
  uniCount.textContent = query
    ? rows.length + ' of ' + universe.length + ' shown'
    : String(universe.length);
  const frag = document.createDocumentFragment();
  for (const pool of rows) {
    const tr = document.createElement('tr');
    cell(tr, 'th', pool.pool);
    cell(tr, 'td', compact(pool.volume_usd), 'Entry-day volume');
    cell(tr, 'td', price(pool.entry), 'Entry');
    cell(tr, 'td', price(pool.exit), 'Exit');
    const ret = cell(tr, 'td', pct(pool.return_pct), 'Return');
    signed(ret, pool.return_pct);
    cell(tr, 'td', statusText(pool.status), 'Status');
    frag.append(tr);
  }
  uniBody.append(frag);
}

function svgEl(tag, attrs) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
  return el;
}

function renderChart(points, budget) {
  chartBody.replaceChildren();
  if (!points || points.length < 2) {
    chartCaption.textContent = 'Not enough daily marks to draw a curve.';
    return;
  }
  const W = 720, H = 220, L = 68, R = 18, T = 16, B = 30;
  const values = points.map(p => p.equity_usd).concat([budget]);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const x = i => L + (i / (points.length - 1)) * (W - L - R);
  const y = v => T + (max - v) / span * (H - T - B);

  chartBody.append(svgEl('line', {
    x1: L, y1: y(budget), x2: W - R, y2: y(budget), class: 'budget-line',
  }));
  chartBody.append(svgEl('polyline', {
    points: points.map((p, i) => x(i) + ',' + y(p.equity_usd)).join(' '),
    class: 'equity-line',
  }));
  points.forEach((p, i) => {
    chartBody.append(svgEl('circle', {
      cx: x(i), cy: y(p.equity_usd), r: 3, class: 'chart-dot',
    }));
  });

  const text = (tx, ty, label, anchor) => {
    const el = svgEl('text', { x: tx, y: ty, class: 'chart-label', 'text-anchor': anchor });
    el.textContent = label;
    return el;
  };
  chartBody.append(text(L - 8, y(max) + 4, money(max), 'end'));
  chartBody.append(text(L - 8, y(min) + 4, money(min), 'end'));
  chartBody.append(text(x(0), H - 8, day(points[0].ts), 'start'));
  chartBody.append(text(x(points.length - 1), H - 8, day(points[points.length - 1].ts), 'end'));
  chartBody.append(text(x(points.length - 1), y(points[points.length - 1].equity_usd) - 9,
    money(points[points.length - 1].equity_usd), 'end'));
  chartCaption.textContent = 'Budget ' + money(budget)
    + '; daily close marks; the final point includes exit slippage and fees.';
}

function render(data) {
  renderMetrics(data);
  resultMeta.textContent = data.mode + '. ' + data.data_source + '. Entry '
    + data.entry_utc + '; exit ' + data.exit_utc + '. ' + data.universe_rule;
  renderChart(data.equity_curve, data.budget_usd);
  renderAttribution(data);
  renderPositions(data);
  universe = data.universe;
  uniFilter.value = '';
  renderUniverse();
  universeDetails.open = false;
  summary.hidden = false;
}

function updateHint() {
  const live = modeSelect.value === 'live';
  holdInput.max = live ? '30' : '4';
  if (!live && Number(holdInput.value) > 4) holdInput.value = '4';
  if (live) {
    modeHint.textContent = 'Live mode uses a present-day listing, so it is '
      + 'survivor-only; the exit is the last complete UTC day. Hold 1-30.';
  } else if (cohortSelect.value === 'new') {
    modeHint.textContent = 'Only pools launched on 2026-10-22. Four qualify; one '
      + 'never traded again and is kept at its last close. Hold 1-4.';
  } else {
    modeHint.textContent = 'Saved cohort: entry is the close of 2026-10-22 '
      + '(2026-10-23 00:00 UTC); exit is the close hold days later. Hold 1-4.';
  }
}

modeSelect.addEventListener('change', updateHint);
cohortSelect.addEventListener('change', updateHint);
uniFilter.addEventListener('input', renderUniverse);

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const payload = Object.fromEntries(new FormData(form).entries());
  payload.live = payload.mode === 'live';
  delete payload.mode;
  for (const key of ['budget', 'min_volume', 'hold_days', 'top']) {
    payload[key] = Number(payload[key]);
  }

  summary.hidden = true;
  metrics.replaceChildren();
  attrBody.replaceChildren();
  posBody.replaceChildren();
  uniBody.replaceChildren();
  chartBody.replaceChildren();
  universe = [];
  statusEl.classList.remove('error');
  button.disabled = true;
  const started = Date.now();
  const tick = () => {
    statusEl.textContent = 'Running backtest... ' + Math.round((Date.now() - started) / 1000) + 's';
  };
  tick();
  const timer = setInterval(tick, 1000);

  try {
    const response = await fetch('/api/backtest', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const text = await response.text();
    let data;
    try {
      data = JSON.parse(text);
    } catch {
      throw new Error('The server returned invalid JSON.');
    }
    if (!response.ok) throw new Error(data.error || 'Request failed (' + response.status + ').');
    render(data);
    statusEl.textContent = 'Done in ' + ((Date.now() - started) / 1000).toFixed(1)
      + 's. Source: ' + data.mode + '.';
  } catch (error) {
    summary.hidden = true;
    statusEl.classList.add('error');
    statusEl.textContent = 'Could not run: ' + error.message;
  } finally {
    clearInterval(timer);
    button.disabled = false;
  }
});
