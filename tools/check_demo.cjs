// Asserts the static demo's fixture matching: each bundled run matches itself,
// a disabled field (absent from FormData) still matches, and other runs do not.
const fs = require('node:fs');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '..', 'docs', 'demo', 'demo.js'), 'utf8');
const helpers = src.match(/const KEYS = [\s\S]*?const runMatches =[\s\S]*?;\n/)[0];
const runs = src.match(/const RUNS = (\{[\s\S]*?\n\});/)[1];
const {runMatches, RUNS} = new Function(helpers + '\nconst RUNS = ' + runs + '\nreturn {runMatches, RUNS};')();
const ok = (name, payload, expected) => {
  const got = runMatches(payload, RUNS[name]);
  if (got !== expected) throw new Error(name + ' expected ' + expected + ' got ' + got);
};
const trend = {live:false,rank:'trend',cohort:'all',top:5,budget:100,min_volume:100,hold_days:14,start_day:0,fee_pct:0.3,min_active_days:1,rebalance_days:4,stop_loss_pct:10,take_profit_pct:25,trailing_stop_pct:12};
ok('trend', trend, true);
ok('trend', {...trend, start_day: undefined}, true);
ok('paper', {live:false,rank:'trend',cohort:'all',top:5,budget:100,min_volume:100,hold_days:14,fee_pct:0.3,min_active_days:1,rebalance_days:2,stop_loss_pct:10,take_profit_pct:25,trailing_stop_pct:12}, true);
ok('trend', {...trend, live:true}, false);
ok('volume', {...trend, rank:'momentum', hold_days:4, rebalance_days:0, stop_loss_pct:0, take_profit_pct:0, trailing_stop_pct:0}, false);
const kinds = Object.keys(RUNS).map(run => runMatches({...RUNS[run]}, RUNS[run]));
if (kinds.filter(Boolean).length !== 4) throw new Error('each bundled run should match itself');
console.log('demo shim checks pass');
