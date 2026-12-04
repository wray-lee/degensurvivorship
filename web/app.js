const form = document.getElementById('run-form');
const status = document.getElementById('status');
const summary = document.getElementById('summary');
const metrics = document.getElementById('metrics');
const attrBody = document.getElementById('attr-body');
const posBody = document.getElementById('pos-body');
const money = n => (n < 0 ? '-' : '') + '$' + Math.abs(n).toFixed(2);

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
    const dt = document.createElement('span');
    dt.textContent = label;
    const dd = document.createElement('strong');
    dd.textContent = value;
    div.append(dt, dd);
    metrics.append(div);
  }
  attrBody.replaceChildren();
  for (const [key, value] of Object.entries(data.attribution_usd)) {
    const tr = document.createElement('tr');
    const th = document.createElement('th');
    th.scope = 'row';
    th.textContent = key.replaceAll('_', ' ');
    const td = document.createElement('td');
    td.dataset.label = 'USD';
    td.textContent = money(value);
    tr.append(th, td);
    attrBody.append(tr);
  }
  posBody.replaceChildren();
  for (const p of data.positions) {
    const tr = document.createElement('tr');
    const th = document.createElement('th');
    th.scope = 'row';
    th.textContent = p.pool;
    const cells = [
      ['Reserve', '
    tr.prepend(th);
    posBody.append(tr);
  }
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  status.textContent = 'Running backtest...';
  const fd = new FormData(form);
  const payload = Object.fromEntries(fd.entries());
  payload.live = payload.mode === 'live';
  delete payload.mode;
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
  }
});
 + p.reserve_usd.toFixed(0)],
      ['Allocated', '
    tr.prepend(th);
    posBody.append(tr);
  }
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  status.textContent = 'Running backtest...';
  const fd = new FormData(form);
  const payload = Object.fromEntries(fd.entries());
  payload.live = payload.mode === 'live';
  delete payload.mode;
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
  }
});
 + p.amount_usd.toFixed(2)],
      ['Slippage', '
    tr.prepend(th);
    posBody.append(tr);
  }
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  status.textContent = 'Running backtest...';
  const fd = new FormData(form);
  const payload = Object.fromEntries(fd.entries());
  payload.live = payload.mode === 'live';
  delete payload.mode;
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
  }
});
 + p.slippage_usd.toFixed(2)],
      ['Status', p.dead_at_exit ? 'dead at exit' : 'traded'],
    ];
    for (const [label, text] of cells) {
      const td = document.createElement('td');
      td.dataset.label = label;
      td.textContent = text;
      tr.append(td);
    }
    tr.prepend(th);
    posBody.append(tr);
  }
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  status.textContent = 'Running backtest...';
  const fd = new FormData(form);
  const payload = Object.fromEntries(fd.entries());
  payload.live = payload.mode === 'live';
  delete payload.mode;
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
  }
});
