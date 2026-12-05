const form = document.getElementById('run-form');
const status = document.getElementById('status');
const summary = document.getElementById('summary');
const metrics = document.getElementById('metrics');
const attrBody = document.getElementById('attr-body');
const posBody = document.getElementById('pos-body');
const button = form.querySelector('button[type="submit"]');
const money = n => (n < 0 ? '-' : '') + '$' + Math.abs(n).toFixed(2);

function cell(row, tag, label, text) {
  const el = document.createElement(tag);
  if (tag === 'th') el.scope = 'row';
  el.textContent = text;
  if (tag === 'td') el.dataset.label = label;
  row.append(el);
  return el;
}

function render(data) {
  summary.hidden = false;
  metrics.replaceChildren();
  const cards = [
    ['Final equity', money(data.final_equity_usd)],
    ['Return', data.return_pct.toFixed(2) + '%'],
    ['Pools in universe', String(data.pools_in_universe)],
    ['Dead at exit', String(data.dead_pools_held)],
  ];
  for (const [label, value] of cards) {
    const div = document.createElement('div');
    div.className = 'metric';
    cell(div, 'span', '', label);
    cell(div, 'strong', '', value);
    metrics.append(div);
  }
  attrBody.replaceChildren();
  for (const [key, value] of Object.entries(data.attribution_usd)) {
    const tr = document.createElement('tr');
    cell(tr, 'th', '', key.replaceAll('_', ' '));
    cell(tr, 'td', 'USD', money(value));
    attrBody.append(tr);
  }
  posBody.replaceChildren();
  for (const p of data.positions) {
    const tr = document.createElement('tr');
    cell(tr, 'th', '', p.pool);
    cell(tr, 'td', 'Reserve', money(p.reserve_usd));
    cell(tr, 'td', 'Allocated', money(p.amount_usd));
    const range = document.createElement('td');
    range.dataset.label = 'Entry / exit';
    range.textContent = p.entry.toPrecision(6) + ' / ' + p.exit.toPrecision(6);
    tr.append(range);
    cell(tr, 'td', 'Status', p.dead_at_exit ? 'no trades at exit' : 'traded');
    posBody.append(tr);
  }
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const fd = new FormData(form);
  const payload = Object.fromEntries(fd.entries());
  payload.live = payload.mode === 'live';
  delete payload.mode;
  status.textContent = 'Running backtest...';
  button.disabled = true;
  try {
    const response = await fetch('/api/backtest', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Request failed');
    render(data);
    status.textContent = 'Done. Source: ' + data.mode + '.';
  } catch (error) {
    status.textContent = 'Could not run: ' + error.message;
  } finally {
    button.disabled = false;
  }
});
