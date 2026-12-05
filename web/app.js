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
  sol_market_usd: 'SOL quote benchmark allocation',
  pool_price_usd: 'Remaining USD price change',
  slippage_usd: 'Slippage',
  fees_usd: 'Fees',
  total_usd: 'Total',
};
let universe = [];
let currentRun = null;
let comparisonRun = null;
const chart = document.getElementById('equity-chart');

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
const statusText = s => s === 'died' ? 'stopped trading · zero recovery'
  : s === 'no trades at exit' ? 'no trades · zero recovery' : 'traded';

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
    ['Closed positions', data.pools_selected + ' / ' + data.pools_in_universe + ' pools'],
    ['No trades at exit (held)', String(data.no_trades_at_exit_held)],
    ['Observed stops in cohort', data.settings.live ? 'Not observable' : String(data.dead_pools_in_universe)],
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
    const name = cell(tr, 'th', p.pool);
    const address = document.createElement('small');
    address.textContent = p.address;
    name.append(address);
    cell(tr, 'td', money(p.amount_usd), 'Allocated');
    cell(tr, 'td', price(p.entry), 'Entry');
    cell(tr, 'td', price(p.exit), 'Exit');
    const pnl = cell(tr, 'td', money(p.pnl_usd), 'PnL');
    signed(pnl, p.pnl_usd);
    const ret = cell(tr, 'td', pct(p.return_pct), 'Return');
    signed(ret, p.return_pct);
    cell(tr, 'td', statusText(p.status) + ' · ' + p.exit_reason + ' · ' + day(p.exit_ts), 'Status');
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
    const name = cell(tr, 'th', pool.pool);
    const address = document.createElement('small');
    address.textContent = pool.address;
    name.append(address);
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
  if (!points || points.length < 2) return;
  const W = Math.max(280, Math.floor(chart.parentElement.clientWidth));
  const H = 250, L = 62, R = 18, T = 24, B = 40;
  chart.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
  const values = points.map(p => p.equity_usd).concat([budget]);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const padding = Math.max((max - min) * 0.12, budget * 0.002, 0.01);
  const low = Math.max(0, min - padding), high = max + padding;
  const x = i => L + i / (points.length - 1) * (W - L - R);
  const y = v => T + (high - v) / (high - low) * (H - T - B);
  const text = (tx, ty, label, anchor) => {
    const el = svgEl('text', { x: tx, y: ty, class: 'chart-label', 'text-anchor': anchor });
    el.textContent = label;
    return el;
  };
  for (let i = 0; i < 4; i++) {
    const value = low + (high - low) * i / 3;
    chartBody.append(svgEl('line', {x1: L, y1: y(value), x2: W - R, y2: y(value), class: 'grid-line'}));
    chartBody.append(text(L - 8, y(value) + 4, value >= 10000 ? compact(value) : money(value), 'end'));
  }
  chartBody.append(svgEl('line', { x1: L, y1: y(budget), x2: W - R, y2: y(budget), class: 'budget-line' }));
  chartBody.append(svgEl('polyline', {
    points: points.map((p, i) => x(i) + ',' + y(p.equity_usd)).join(' '), class: 'equity-line',
  }));
  const crosshair = svgEl('line', {y1: T, y2: H - B, class: 'crosshair', visibility: 'hidden'});
  const show = i => {
    crosshair.setAttribute('x1', x(i));
    crosshair.setAttribute('x2', x(i));
    crosshair.setAttribute('visibility', 'visible');
    document.getElementById('chart-readout').textContent = day(points[i].ts) + ' · ' + money(points[i].equity_usd);
  };
  points.forEach((p, i) => {
    chartBody.append(svgEl('circle', {cx: x(i), cy: y(p.equity_usd), r: 4, class: 'chart-dot'}));
  });
  chartBody.append(crosshair);
  const overlay = svgEl('rect', {x: L, y: T, width: W - L - R, height: H - T - B, fill: 'transparent'});
  overlay.addEventListener('pointermove', event => {
    const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(chart.getScreenCTM().inverse());
    const index = Math.round((point.x - L) / (W - L - R) * (points.length - 1));
    show(Math.max(0, Math.min(points.length - 1, index)));
  });
  chartBody.append(overlay);
  chartBody.append(text(L, H - 12, day(points[0].ts), 'start'));
  chartBody.append(text(W - R, H - 12, day(points.at(-1).ts), 'end'));
  const last = points.at(-1);
  chartBody.append(text(W - R, Math.max(T + 12, y(last.equity_usd) - 12), money(last.equity_usd), 'end'));
  chartCaption.textContent = 'Daily USD equity. Dashed line is the initial ' + money(budget)
    + ' budget. Quiet holding days carry the last traded close. Unavailable deadline exits have zero recovery. Realized exits include costs.';
  const tbody = document.getElementById('curve-body');
  tbody.replaceChildren();
  for (const p of points) {
    const row = document.createElement('tr');
    cell(row, 'th', day(p.ts));
    cell(row, 'td', money(p.equity_usd));
    tbody.append(row);
  }
}

function render(data) {
  currentRun = data;
  document.getElementById('paper-results').hidden = true;
  document.getElementById('historical-results').hidden = false;
  document.getElementById('chart-readout').textContent = 'Hover over a daily mark or use the table below.';
  summary.hidden = false;
  document.getElementById('pin-run').disabled = false;
  document.getElementById('comparison').textContent = comparisonRun
    ? 'Previous ' + comparisonRun.rank + ' run ' + pct(comparisonRun.return_pct)
      + ' (' + comparisonRun.entry_utc + '). Current ' + data.rank + ' run '
      + pct(data.return_pct) + ' (' + data.entry_utc + '). Difference '
      + (data.return_pct - comparisonRun.return_pct).toFixed(2) + ' percentage points.' : '';
  document.getElementById('validation-notice').textContent = data.validation_notice || 'Live sample has no saved sequential validation.';
  const rounds = document.getElementById('rounds-body');
  rounds.replaceChildren();
  for (const round of data.walk_forward || []) {
    const row = document.createElement('tr');
    cell(row, 'th', round.entry_utc);
    cell(row, 'td', round.exit_utc);
    cell(row, 'td', round.positions);
    cell(row, 'td', pct(round.return_pct));
    rounds.append(row);
  }
  renderMetrics(data);
  resultMeta.textContent = data.mode + '. ' + data.data_source + '. Entry '
    + data.entry_utc + '; exit ' + data.exit_utc + '. ' + data.universe_rule;
  renderChart(data.equity_curve, data.budget_usd);
  renderAttribution(data);
  renderPositions(data);
  universe = data.universe;
  uniFilter.value = '';
  universeDetails.open = false;
  uniBody.replaceChildren();
  uniCount.textContent = String(universe.length);
  summary.hidden = false;
}

function renderPaper(data) {
  currentRun = data;
  summary.hidden = false;
  document.getElementById('paper-results').hidden = false;
  document.getElementById('historical-results').hidden = true;
  document.getElementById('pin-run').disabled = true;
  document.getElementById('comparison').textContent = '';
  metrics.replaceChildren();
  resultMeta.textContent = data.source + '. ' + data.notice;
  document.getElementById('paper-summary').textContent = 'As of ' + day(data.last_ts)
    + ' UTC · equity ' + money(data.equity_usd) + ' · cash ' + money(data.cash_usd)
    + ' · open positions ' + data.positions.length + ' · total fills ' + data.fills.length;
  const fills = document.getElementById('fills-body');
  fills.replaceChildren();
  for (const fill of data.fills.slice().reverse()) {
    const row = document.createElement('tr');
    cell(row, 'th', day(fill.ts));
    cell(row, 'td', fill.side);
    const address = cell(row, 'td', fill.address);
    address.className = 'fill-address';
    cell(row, 'td', price(fill.price));
    cell(row, 'td', money(fill.cash_delta_usd));
    cell(row, 'td', fill.reason);
    fills.append(row);
  }
}

function updateHint() {
  const paper = modeSelect.value === 'paper';
  const live = modeSelect.value !== 'demo';
  button.textContent = paper ? 'Tick paper ledger' : 'Run backtest';
  cohortSelect.disabled = paper;
  if (paper) cohortSelect.value = 'all';
  const offset = document.getElementById('start-day');
  offset.disabled = live;
  holdInput.max = live ? '30' : String(28 - Number(offset.value));
  if (Number(holdInput.value) > Number(holdInput.max)) holdInput.value = holdInput.max;
  modeHint.textContent = paper
    ? 'Tick the persistent local paper ledger using newly completed UTC daily candles. Same-day retries add no fills. Keep settings identical when resuming. The CLI supports continuous polling.'
    : live
    ? 'Current sample, first 10 pages per quote token. Requires a local API key. Survivors only. Last complete UTC day exit.'
    : 'Saved sample, 200 pages per quote token. Offset 0 enters 2026-10-23 UTC. Up to 28 forward days. Quiet-day marks carry forward. Unavailable deadline exits receive zero recovery. Active-day filter uses preceding daily volume. Historical holder and transaction counts are unavailable.';
}

modeSelect.addEventListener('change', updateHint);
cohortSelect.addEventListener('change', updateHint);
uniFilter.addEventListener('input', renderUniverse);
universeDetails.addEventListener('toggle', () => { if (universeDetails.open) renderUniverse(); });
document.getElementById('start-day').addEventListener('input', updateHint);
document.getElementById('export-run').addEventListener('click', () => {
  const url = URL.createObjectURL(new Blob([JSON.stringify(currentRun, null, 2)], {type: 'application/json'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = currentRun.fills ? 'paper-ledger.json' : 'backtest.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
document.getElementById('pin-run').addEventListener('click', () => {
  comparisonRun = currentRun;
  document.getElementById('comparison').textContent = 'Kept ' + currentRun.rank + ' run, ' + pct(currentRun.return_pct) + '. Run another configuration to compare.';
});
new ResizeObserver(() => {
  if (currentRun && currentRun.equity_curve && !summary.hidden) renderChart(currentRun.equity_curve, currentRun.budget_usd);
}).observe(chart.parentElement);
updateHint();

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const payload = Object.fromEntries(new FormData(form).entries());
  const paper = payload.mode === 'paper';
  payload.live = payload.mode === 'live';
  delete payload.mode;
  for (const key of ['budget', 'min_volume', 'hold_days', 'top', 'start_day', 'fee_pct', 'min_active_days', 'stop_loss_pct', 'take_profit_pct', 'trailing_stop_pct', 'rebalance_days']) {
    if (key in payload) payload[key] = Number(payload[key]);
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
    statusEl.textContent = (paper ? 'Ticking paper ledger... ' : 'Running backtest... ') + Math.round((Date.now() - started) / 1000) + 's';
  };
  tick();
  const timer = setInterval(tick, 1000);

  try {
    const response = await fetch(paper ? '/api/paper' : '/api/backtest', {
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
    if (paper) renderPaper(data);
    else render(data);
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
