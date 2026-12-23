import assert from 'node:assert/strict';
import test from 'node:test';
import { simulate, toCsv, validateParams } from './public/static/simulation.js';

const base = {
  cell: 'T', days: 2, replicates: 10, seed: 42, peri: 12, tumor: 2,
  capacity: 100, recruit: 0, migrate: 0, divide: 0, death: 0,
};

test('zero total rate preserves both initial counts at every sample', () => {
  const {runs, times} = simulate(base);
  assert.equal(times[0], 0);
  assert.equal(times.at(-1), 2);
  assert.equal(times.length, 101);
  assert.equal(runs.length, 10);
  for (const run of runs) {
    assert.deepEqual(run.peri, Array(101).fill(12));
    assert.deepEqual(run.tumor, Array(101).fill(2));
  }
});

test('migration conserves the total and only transfers cells toward the tumor', () => {
  const {runs} = simulate({...base, migrate: 0.9});
  for (const run of runs) {
    run.peri.forEach((count, index) => {
      assert.equal(count + run.tumor[index], 14);
      if (index > 0) assert.ok(count <= run.peri[index - 1]);
    });
    assert.ok(run.tumor.at(-1) > 2);
  }
});

test('seeded ensembles follow the migration-only binomial model', () => {
  const params = {...base, cell: 'NK', migrate: 0.45, replicates: 200};
  const result = simulate(params);
  assert.deepEqual(result, simulate(params));
  assert.notDeepEqual(result.runs, simulate({...params, seed: 43}).runs);
  const observedMean = result.runs.reduce((total, run) => total + run.peri.at(-1), 0) / params.replicates;
  const expectedMean = params.peri * Math.exp(-params.migrate * params.days);
  assert.ok(Math.abs(observedMean - expectedMean) < 0.5);
  for (const {low, median, high} of result.summary.tumor) {
    assert.ok(low <= median && median <= high);
  }
});

test('recruitment introduces peripheral cells into an initially empty system', () => {
  const {runs} = simulate({...base, peri: 0, tumor: 0, recruit: 30});
  for (const run of runs) {
    assert.equal(run.peri[0], 0);
    assert.ok(run.peri.at(-1) > 0);
    assert.ok(run.tumor.every(count => count === 0));
  }
});

test('cell death is absorbing without recruitment or division', () => {
  const {runs} = simulate({...base, days: 30, death: 2});
  for (const run of runs) {
    assert.equal(run.peri.at(-1), 0);
    assert.equal(run.tumor.at(-1), 0);
    assert.ok(run.tumor.every(count => count >= 0));
  }
});

test('intratumoral division and density-dependent death act within the tumor', () => {
  const initial = {...base, peri: 0, tumor: 200, divide: 1, replicates: 40};
  const {runs} = simulate(initial);
  const mean = runs.reduce((sum, run) => sum + run.tumor.at(-1), 0) / initial.replicates;
  assert.ok(mean < initial.tumor && mean > 50);
  assert.ok(runs.every(run => run.peri.every(count => count === 0)));
  const results = simulate({...initial, tumor: 10});
  assert.ok(results.summary.tumor.at(-1).median > 10);
});

test('input validation enforces supported bounds and cell labels', () => {
  for (const overrides of [
    {recruit: ''}, {death: -1}, {days: 1.5}, {replicates: 201}, {seed: Infinity}, {cell: 'unknown'},
  ]) {
    assert.throws(() => validateParams({...base, ...overrides}));
  }
  assert.equal(validateParams({...base, seed: '0'}).seed, 0);
});

test('CSV exports the settings and every sampled replicate', () => {
  const result = simulate({...base, cell: 'B', replicates: 2});
  const [header, ...rows] = toCsv(result).trim().split('\r\n');
  assert.equal(rows.length, 202);
  assert.equal(rows[0], 'B,42,2,2,1,0,12,2,12,2,100,0,0,0,0');
  assert.equal(rows.at(-1), 'B,42,2,2,2,2,12,2,12,2,100,0,0,0,0');
  assert.equal(rows[0].split(',').length, header.split(',').length);
});
