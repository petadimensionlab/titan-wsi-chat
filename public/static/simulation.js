const seriesNames = ['peri', 'tumor'];
const cellTypes = ['T', 'B', 'NK'];
const sampleCount = 101;
const eventLimit = 5_000_000;
const countLimit = 100_000;

export function validateParams(input) {
  const params = { cell: input.cell };
  if (!cellTypes.includes(params.cell)) throw new Error('細胞種を選択してください。');

  for (const [key, label, min, max, integer] of [
    ['days', '観察期間', 1, 365, true],
    ['replicates', '反復数', 1, 200, true],
    ['seed', '乱数シード', 0, 2 ** 32 - 1, true],
    ['peri', '周辺の初期細胞数', 0, 10_000, true],
    ['tumor', '腫瘍内の初期細胞数', 0, 10_000, true],
    ['capacity', '腫瘍内の収容力', 1, 10_000, true],
    ['recruit', '流入率', 0, 500, false],
    ['migrate', '移動率', 0, 10, false],
    ['divide', '増殖率', 0, 10, false],
    ['death', '消失率', 0, 10, false],
  ]) {
    const value = Number(input[key]);
    if (input[key] == null || String(input[key]).trim() === '' || !Number.isFinite(value)
      || value < min || value > max || (integer && !Number.isInteger(value))) {
      throw new Error(`${label}は ${min}〜${max} の${integer ? '整数' : '数値'}を入力してください。`);
    }
    params[key] = value;
  }
  return params;
}

// Mulberry32 with midpoint uniforms, so neither endpoint is passed to log().
function generator(seed) {
  let state = seed;
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let value = Math.imul(state ^ (state >>> 15), state | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return (((value ^ (value >>> 14)) >>> 0) + 0.5) / 2 ** 32;
  };
}

// Cells in a compartment have identical propensities. First sample the event
// class by total propensity, then choose its cell uniformly within that class.
function trajectory(params, times, random, budget) {
  let nextId = 0;
  const peri = Array.from({length: params.peri}, () => nextId++);
  const tumor = Array.from({length: params.tumor}, () => nextId++);
  const samples = { peri: [], tumor: [] };

  function removeCell(cells) {
    const index = Math.floor(random() * cells.length);
    const cell = cells[index];
    cells[index] = cells[cells.length - 1];
    cells.pop();
    return cell;
  }

  let time = 0;
  let sample = 0;
  function sampleBefore(nextTime) {
    while (sample < times.length && times[sample] < nextTime) {
      samples.peri.push(peri.length);
      samples.tumor.push(tumor.length);
      sample++;
    }
  }

  while (sample < times.length) {
    const recruitment = params.recruit;
    const migration = recruitment + params.migrate * peri.length;
    const periDeath = migration + params.death * peri.length;
    const division = periDeath + params.divide * tumor.length;
    const total = division + (params.death + params.divide * tumor.length / params.capacity) * tumor.length;
    const nextTime = total > 0 ? time - Math.log(random()) / total : Infinity;

    sampleBefore(nextTime);
    if (sample === times.length) break;
    time = nextTime;
    budget.remaining--;
    if (budget.remaining < 0) throw new Error('イベント数が上限に達しました。期間、反復数、またはいずれかの率を下げてください。');

    const event = random() * total;
    if (event < recruitment) {
      peri.push(nextId++);
    } else if (event < migration) {
      tumor.push(removeCell(peri));
    } else if (event < periDeath) {
      removeCell(peri);
    } else if (event < division) {
      // All possible parents have identical propensities and offspring state.
      tumor.push(nextId++);
    } else {
      removeCell(tumor);
    }

    if (peri.length + tumor.length > countLimit) {
      throw new Error('細胞数が上限に達しました。流入率、増殖率、または観察期間を下げてください。');
    }
  }
  return samples;
}

function quantile(values, q) {
  const index = (values.length - 1) * q;
  const lower = Math.floor(index);
  return values[lower] + (values[Math.ceil(index)] - values[lower]) * (index - lower);
}

export function simulate(input, onProgress = () => {}) {
  const params = validateParams(input);
  const times = Array.from({length: sampleCount}, (_, index) => params.days * index / (sampleCount - 1));
  const budget = {remaining: eventLimit};
  const random = generator(params.seed);
  const runs = [];
  for (let index = 0; index < params.replicates; index++) {
    runs.push(trajectory(params, times, random, budget));
    if ((index + 1) % 5 === 0 || index + 1 === params.replicates) onProgress(index + 1);
  }
  const summary = Object.fromEntries(seriesNames.map(name => [
    name, times.map((_, index) => {
      const values = runs.map(run => run[name][index]).sort((a, b) => a - b);
      return {low: quantile(values, 0.1), median: quantile(values, 0.5), high: quantile(values, 0.9)};
    }),
  ]));
  return {params, times, runs, summary};
}

export function toCsv({params, times, runs}) {
  const columns = ['cell_type', 'seed', 'duration_days', 'replicates', 'replicate', 'day',
    'peritumoral_count', 'intratumoral_count', 'initial_peritumoral', 'initial_intratumoral',
    'carrying_capacity', 'recruitment_per_day', 'migration_per_cell_day',
    'division_per_cell_day', 'loss_per_cell_day'];
  const rows = [columns.join(',')];
  runs.forEach((run, replicate) => {
    times.forEach((time, index) => rows.push([
      params.cell, params.seed, params.days, params.replicates, replicate + 1, time,
      run.peri[index], run.tumor[index], params.peri, params.tumor, params.capacity,
      params.recruit, params.migrate, params.divide, params.death,
    ].join(',')));
  });
  return rows.join('\r\n') + '\r\n';
}

function initPage() {
  const form = document.querySelector('#simulationForm');
  if (!form) return;
  const runButton = document.querySelector('#runSimulation');
  const stopButton = document.querySelector('#stopSimulation');
  const status = document.querySelector('#simulationStatus');
  const resultBox = document.querySelector('#simulationResults');
  const resultTitle = document.querySelector('#simulationResultTitle');
  const canvas = document.querySelector('#simulationChart');
  const chartControls = document.querySelector('#simulationSeries');
  const download = document.querySelector('#simulationDownload');
  const formatter = new Intl.NumberFormat('ja', {maximumFractionDigits: 1});
  const display = {
    peri: {name: '腫瘍周辺', color: '#815097', fill: 'rgba(129, 80, 151, .12)'},
    tumor: {name: '腫瘍内', color: '#006d64', fill: 'rgba(0, 109, 100, .14)'},
  };
  let worker;
  let result;

  function draw() {
    if (!result || resultBox.hidden) return;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width || !height) return;
    const scale = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    const ctx = canvas.getContext('2d');
    ctx.scale(scale, scale);
    const selected = chartControls.value === 'both' ? seriesNames : [chartControls.value];
    const peak = Math.max(1, ...selected.flatMap(name => result.summary[name].map(point => point.high)));
    const unit = 10 ** Math.floor(Math.log10(peak / 4));
    const step = Math.max(1, Math.ceil(peak / 4 / unit) * unit);
    const x = time => 57 + time / result.params.days * (width - 72);
    const y = n => height - 46 - n / (step * 4) * (height - 67);

    ctx.font = '12px system-ui, sans-serif';
    ctx.fillStyle = '#576e7c';
    ctx.strokeStyle = '#dce4ea';
    ctx.textAlign = 'right';
    for (let index = 0; index <= 4; index++) {
      const value = index * step;
      ctx.fillText(formatter.format(value), x(0) - 8, y(value) + 4);
      ctx.beginPath();
      ctx.moveTo(x(0), y(value));
      ctx.lineTo(x(result.params.days), y(value));
      ctx.stroke();
    }
    ctx.textAlign = 'center';
    for (let index = 0; index <= 4; index++) {
      const time = result.params.days * index / 4;
      ctx.fillText(formatter.format(time), x(time), height - 26);
    }
    ctx.fillText('経過日数（日）', (x(0) + x(result.params.days)) / 2, height - 6);
    ctx.textAlign = 'left';
    ctx.fillText('細胞数', 0, 13);

    function trace(points, stat, backwards = false) {
      for (let offset = 0; offset < points.length; offset++) {
        const index = backwards ? points.length - offset - 1 : offset;
        ctx.lineTo(x(result.times[index]), y(points[index][stat]));
      }
    }
    for (const name of selected) {
      const points = result.summary[name];
      ctx.fillStyle = display[name].fill;
      ctx.beginPath();
      trace(points, 'high');
      trace(points, 'low', true);
      ctx.closePath();
      ctx.fill();
    }
    for (const name of selected) {
      ctx.strokeStyle = display[name].color;
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      trace(result.summary[name], 'median');
      ctx.stroke();
    }
    document.querySelector('#simulationLegend').replaceChildren(...selected.map(name => {
      const item = document.createElement('span');
      item.style.setProperty('--series-color', display[name].color);
      item.className = 'series';
      item.textContent = display[name].name;
      return item;
    }));
  }

  function finish(message) {
    worker?.terminate();
    worker = undefined;
    runButton.disabled = false;
    stopButton.disabled = true;
    status.textContent = message;
  }

  form.addEventListener('submit', event => {
    event.preventDefault();
    if (worker) return;
    try {
      const params = validateParams(Object.fromEntries(new FormData(form)));
      worker = new Worker(import.meta.url, {type: 'module'});
      runButton.disabled = true;
      stopButton.disabled = false;
      status.textContent = '計算中…';
      worker.addEventListener('error', () => finish('計算を開始できませんでした。'));
      worker.addEventListener('message', ({data}) => {
        if (data.error) {
          finish(data.error);
        } else if (data.result) {
          result = data.result;
          window.titanLog?.('simulation',{seed:result.params.seed,count:result.params.replicates});
          resultTitle.textContent = `${result.params.cell} 細胞 · ${result.params.days} 日間 · ${result.params.replicates} 反復`;
          for (const name of seriesNames) {
            const {low, median, high} = result.summary[name].at(-1);
            document.querySelector(`#summary-${name}-median`).textContent = formatter.format(median);
            document.querySelector(`#summary-${name}-range`).textContent = `${formatter.format(low)}–${formatter.format(high)}`;
          }
          resultBox.hidden = false;
          document.querySelector('#simulationPlaceholder').hidden = true;
          draw();
          finish('計算が完了しました。');
        } else {
          status.textContent = `計算中… ${data.progress} / ${params.replicates} 反復`;
        }
      });
      worker.postMessage(params);
    } catch (error) {
      finish(error.message);
    }
  });
  stopButton.addEventListener('click', () => finish('計算を中止しました。'));
  chartControls.addEventListener('change', draw);
  new ResizeObserver(draw).observe(canvas);
  download.addEventListener('click', () => {
    if (!result) return;
    const file = new Blob([toCsv(result)], {type: 'text/csv;charset=utf-8'});
    const url = URL.createObjectURL(file);
    const link = document.createElement('a');
    link.href = url;
    link.download = `titan-infiltration-${result.params.cell}-${result.params.seed}.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
}

if (typeof document !== 'undefined') {
  initPage();
} else if (typeof WorkerGlobalScope !== 'undefined' && self instanceof WorkerGlobalScope) {
  self.addEventListener('message', ({data}) => {
    try {
      self.postMessage({result: simulate(data, progress => self.postMessage({progress}))});
    } catch (error) {
      self.postMessage({error: error.message});
    }
  });
}
