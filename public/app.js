import { TimeChart, formatStamp } from '/chart.js';

/* Stateless backend: the server only parses/computes/exports, nothing is
 * persisted. Every dataset the browser has parsed lives in `state.datasets`
 * for the life of the tab and gets resent on every report/export call. */

const PALETTE = [
  '#38bdf8', '#f472b6', '#4ade80', '#fbbf24', '#a78bfa', '#fb923c',
  '#2dd4bf', '#f87171', '#818cf8', '#facc15', '#34d399', '#e879f9',
];

const CHANNELS = {
  temperature: { label: 'Temperature', unit: '°C', short: 'Temp' },
  humidity: { label: 'Humidity', unit: '%RH', short: 'Hum' },
  dew_point: { label: 'Dew point', unit: '°C', short: 'Dew' },
};
const VALUE_COLUMNS = Object.keys(CHANNELS);

const el = (id) => document.getElementById(id);
const state = { datasets: [], report: null, preset: 'all', charts: [] };

/* ---------------- helpers ---------------- */

const colorFor = (index) => PALETTE[index % PALETTE.length];

function toLocalInput(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T` +
         `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function toast(message, isError = false) {
  const node = el('toast');
  node.textContent = message;
  node.classList.toggle('error', isError);
  node.hidden = false;
  clearTimeout(node._timer);
  node._timer = setTimeout(() => { node.hidden = true; }, isError ? 6500 : 3200);
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  if (!response.ok) {
    let detail = response.statusText;
    try { detail = (await response.json()).detail || detail; } catch { /* not json */ }
    throw new Error(detail);
  }
  return response;
}

const fmt = (value, digits = 2) =>
  value === null || value === undefined ? '—' : Number(value).toFixed(digits);

/* Derived per-logger metadata that the server used to compute -- now done
 * client-side since the browser is the only place with the full series. */
function describe(dataset) {
  const stamps = dataset.timestamps;
  const rows = stamps.length;
  let interval = null;
  if (rows > 1) {
    const deltas = [];
    for (let i = 1; i < rows; i++) {
      deltas.push((Date.parse(stamps[i]) - Date.parse(stamps[i - 1])) / 1000);
    }
    deltas.sort((a, b) => a - b);
    interval = deltas[Math.floor(deltas.length / 2)];
  }
  return { rows, start: stamps[0], end: stamps[rows - 1], interval };
}

function toPayload(dataset) {
  const payload = { id: dataset.id, name: dataset.name, timestamps: dataset.timestamps, limits: dataset.limits };
  for (const channel of VALUE_COLUMNS) {
    if (dataset[channel]) payload[channel] = dataset[channel];
  }
  return payload;
}

/* ---------------- datasets (client-held) ---------------- */

function uniqueName(base) {
  const taken = new Set(state.datasets.map((d) => d.name));
  if (!taken.has(base)) return base;
  for (let i = 2; i < 100; i++) {
    if (!taken.has(`${base} (${i})`)) return `${base} (${i})`;
  }
  return `${base} (${Math.random().toString(36).slice(2, 6)})`;
}

function updateCoverage() {
  const active = state.datasets.filter((d) => d.enabled);
  if (!active.length) {
    el('coverage').textContent = state.datasets.length
      ? `${state.datasets.length} file(s) loaded · none selected`
      : 'no data loaded';
    return;
  }
  const rows = active.reduce((sum, d) => sum + describe(d).rows, 0);
  const starts = active.map((d) => Date.parse(describe(d).start));
  const ends = active.map((d) => Date.parse(describe(d).end));
  el('coverage').textContent =
    `${active.length} logger${active.length > 1 ? 's' : ''} · ${rows.toLocaleString()} readings · ` +
    `${formatStamp(Math.min(...starts))} → ${formatStamp(Math.max(...ends))}`;
}

function renderLoggers() {
  const host = el('loggerList');
  el('clearAll').hidden = state.datasets.length === 0;

  if (!state.datasets.length) {
    host.innerHTML = '<p class="empty">Nothing loaded yet.</p>';
    return;
  }

  host.innerHTML = '';
  state.datasets.forEach((dataset, index) => {
    const meta = describe(dataset);
    const card = document.createElement('div');
    card.className = 'logger' + (dataset.enabled ? '' : ' off');

    const top = document.createElement('div');
    top.className = 'logger-top';

    const check = document.createElement('input');
    check.type = 'checkbox';
    check.checked = dataset.enabled;
    check.title = 'Include in the report';
    check.onchange = () => setDataset(dataset.id, { enabled: check.checked });

    const swatch = document.createElement('span');
    swatch.className = 'swatch';
    swatch.style.background = colorFor(index);

    const name = document.createElement('input');
    name.className = 'logger-name';
    name.value = dataset.name;
    name.title = 'Click to rename';
    name.onchange = () => setDataset(dataset.id, { name: name.value.trim() || dataset.name });

    const remove = document.createElement('button');
    remove.className = 'icon-btn';
    remove.textContent = '×';
    remove.title = 'Remove this file';
    remove.onclick = () => {
      state.datasets = state.datasets.filter((d) => d.id !== dataset.id);
      renderLoggers();
      updateCoverage();
      refresh();
    };

    top.append(check, swatch, name, remove);

    const rowsLine = document.createElement('div');
    rowsLine.className = 'logger-meta';
    const interval = meta.interval ? ` · every ${formatInterval(meta.interval)}` : '';
    rowsLine.textContent = `${meta.rows.toLocaleString()} readings${interval}`;

    const span = document.createElement('div');
    span.className = 'logger-meta';
    span.textContent = `${formatStamp(Date.parse(meta.start))} → ${formatStamp(Date.parse(meta.end))}`;

    const tags = document.createElement('div');
    tags.className = 'tags';
    dataset.channels.forEach((channel) => {
      const tag = document.createElement('span');
      tag.className = 'tag';
      tag.textContent = CHANNELS[channel].short;
      tags.append(tag);
    });
    const extremes = dataset.deviceExtremes && dataset.deviceExtremes.temperature;
    if (extremes && (extremes[0] !== null || extremes[1] !== null)) {
      const tag = document.createElement('span');
      tag.className = 'tag';
      tag.title = 'Extremes the device recorded over its whole memory';
      tag.textContent = `device ${fmt(extremes[0], 1)}…${fmt(extremes[1], 1)}°C`;
      tags.append(tag);
    }

    card.append(top, rowsLine, span, tags, buildLimitRow(dataset));
    host.append(card);
  });
}

function formatInterval(seconds) {
  if (seconds < 60) return `${Math.round(seconds)}s`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}min`;
  return `${(seconds / 3600).toFixed(1)}h`;
}

/* Alarm thresholds used for the excursion count and the chart band. Prefilled
 * from the file when it declares them (the TDL exports do), editable always. */
function buildLimitRow(dataset) {
  const row = document.createElement('div');
  row.className = 'limit-row';

  const label = document.createElement('span');
  label.textContent = 'Limits °C';
  label.title = 'Readings outside this band are counted as excursions';
  row.append(label);

  const current = (dataset.limits && dataset.limits.temperature) || [null, null];
  const inputs = ['low', 'high'].map((kind, i) => {
    const input = document.createElement('input');
    input.type = 'number';
    input.step = '0.1';
    input.placeholder = kind;
    input.value = current[i] === null || current[i] === undefined ? '' : current[i];
    return input;
  });

  const commit = () => {
    const [low, high] = inputs.map((i) => (i.value === '' ? null : Number(i.value)));
    setDataset(dataset.id, { limits: { ...dataset.limits, temperature: [low, high] } });
  };
  inputs.forEach((input) => {
    input.onchange = commit;
    row.append(input);
  });

  return row;
}

function setDataset(id, changes) {
  const dataset = state.datasets.find((d) => d.id === id);
  if (!dataset) return;
  Object.assign(dataset, changes);
  renderLoggers();
  updateCoverage();
  refresh();
}

/* ---------------- upload ---------------- */

async function upload(fileList) {
  const files = [...fileList];
  if (!files.length) return;

  const status = el('uploadStatus');
  status.hidden = false;
  status.classList.remove('error');
  status.textContent = `Reading ${files.length} file(s)…`;

  const form = new FormData();
  files.forEach((file) => form.append('files', file));

  try {
    const result = await (await api('/api/parse', { method: 'POST', body: form })).json();

    for (const record of result.added) {
      state.datasets.push({
        id: record.id,
        name: uniqueName(record.name),
        sourceFile: record.sourceFile,
        sourceFormat: record.sourceFormat,
        instrument: record.instrument,
        channels: record.channels,
        limits: record.limits || {},
        deviceExtremes: record.deviceExtremes || {},
        enabled: true,
        timestamps: record.timestamps,
        temperature: record.temperature || null,
        humidity: record.humidity || null,
        dew_point: record.dew_point || null,
      });
    }
    renderLoggers();
    updateCoverage();

    if (result.failed.length) {
      status.classList.add('error');
      status.innerHTML = result.failed
        .map((f) => `<div><strong>${f.file}</strong>: ${f.error}</div>`)
        .join('');
    } else {
      status.textContent = `Loaded ${result.added.length} file(s).`;
      setTimeout(() => { status.hidden = true; }, 4000);
    }

    if (result.added.length) {
      applyPreset('all');
      await refresh();
    }
  } catch (error) {
    status.classList.add('error');
    status.textContent = error.message;
  }
}

/* ---------------- range ---------------- */

function applyPreset(preset) {
  state.preset = preset;
  document.querySelectorAll('#presets button').forEach((b) =>
    b.classList.toggle('on', b.dataset.preset === preset)
  );
  const active = state.datasets.filter((d) => d.enabled);
  if (!active.length) return;

  const starts = active.map((d) => Date.parse(describe(d).start));
  const ends = active.map((d) => Date.parse(describe(d).end));
  const coverageStart = Math.min(...starts);
  const coverageEnd = Math.max(...ends);
  const spans = { '24h': 864e5, '7d': 7 * 864e5, '30d': 30 * 864e5 };

  el('endInput').value = toLocalInput(new Date(coverageEnd).toISOString());
  el('startInput').value = toLocalInput(
    new Date(
      preset === 'all' ? coverageStart : Math.max(coverageStart, coverageEnd - spans[preset])
    ).toISOString()
  );
}

function currentQuery() {
  const start = el('startInput').value;
  const end = el('endInput').value;
  return {
    start: start || null,
    end: end || null,
    points: 1500,
    datasets: state.datasets.filter((d) => d.enabled).map(toPayload),
  };
}

/* ---------------- report ---------------- */

async function refresh() {
  const host = el('results');
  state.charts.forEach((c) => c.destroy());
  state.charts = [];

  if (!state.datasets.some((d) => d.enabled)) {
    host.innerHTML = '';
    el('rangeNote').textContent = '';
    return;
  }

  try {
    const report = await (await api('/api/report', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(currentQuery()),
    })).json();
    state.report = report;
    render(report);
  } catch (error) {
    toast(error.message, true);
  }
}

function render(report) {
  const host = el('results');
  host.innerHTML = '';

  const indexOf = new Map(state.datasets.map((d, i) => [d.id, i]));
  const total = report.loggers.reduce((sum, l) => sum + l.rows, 0);
  el('rangeNote').textContent = total
    ? `${total.toLocaleString()} readings in range across ${report.loggers.filter((l) => l.rows).length} logger(s).`
    : 'No readings fall inside this range.';

  host.append(buildStatsPanel(report, indexOf));

  for (const channel of Object.keys(CHANNELS)) {
    const usable = report.loggers.filter(
      (l) => l.channels.includes(channel) && l.series[channel]?.some((v) => v !== null)
    );
    if (usable.length) host.append(buildChartPanel(channel, usable, indexOf));
  }
}

function buildStatsPanel(report, indexOf) {
  const panel = document.createElement('section');
  panel.className = 'panel';
  panel.innerHTML = '<div class="section-title">Statistics for the selected range</div>';

  const wrap = document.createElement('div');
  wrap.className = 'stats-table-wrap';

  const table = document.createElement('table');
  table.className = 'stats';
  table.innerHTML = `
    <thead><tr>
      <th>Logger</th><th>Channel</th><th>Readings</th>
      <th>Min</th><th>Max</th><th>Average</th><th>MKT</th>
      <th>Min at</th><th>Max at</th><th>Excursions</th>
    </tr></thead>`;

  const body = document.createElement('tbody');
  let rows = 0;

  for (const logger of report.loggers) {
    for (const channel of logger.channels) {
      const stats = logger.stats[channel];
      if (!stats || !stats.count) continue;
      rows++;
      const { unit } = CHANNELS[channel];
      const tr = document.createElement('tr');

      const nameCell = document.createElement('td');
      nameCell.innerHTML =
        `<span class="name-cell"><i class="swatch" style="background:${colorFor(indexOf.get(logger.id))}"></i>${logger.name}</span>`;

      const cells = [
        nameCell,
        cell(CHANNELS[channel].label),
        cell(stats.count.toLocaleString()),
        cell(`${fmt(stats.minimum, 1)} ${unit}`, 'metric'),
        cell(`${fmt(stats.maximum, 1)} ${unit}`, 'metric'),
        cell(`${fmt(stats.average)} ${unit}`, 'metric'),
        cell(stats.mkt === null ? '—' : `${fmt(stats.mkt)} ${unit}`, stats.mkt === null ? 'muted' : 'mkt'),
        cell(formatStamp(Date.parse(stats.minimum_at)), 'muted tiny'),
        cell(formatStamp(Date.parse(stats.maximum_at)), 'muted tiny'),
        cell(
          stats.limit_low === null && stats.limit_high === null ? '—' : stats.excursions.toLocaleString(),
          stats.excursions > 0 ? 'breach' : 'muted'
        ),
      ];
      cells.forEach((c) => tr.append(c));
      body.append(tr);
    }
  }

  if (!rows) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 10;
    td.className = 'muted';
    td.textContent = 'No readings in this range.';
    tr.append(td);
    body.append(tr);
  }

  table.append(body);
  wrap.append(table);
  panel.append(wrap);
  return panel;
}

function cell(text, className = '') {
  const td = document.createElement('td');
  td.textContent = text;
  if (className) td.className = className;
  return td;
}

function buildChartPanel(channel, loggers, indexOf) {
  const { label, unit } = CHANNELS[channel];
  const panel = document.createElement('section');
  panel.className = 'panel chart-panel';

  const head = document.createElement('div');
  head.className = 'chart-head';
  head.innerHTML = `<div class="section-title" style="margin:0">${label} (${unit})</div>`;
  panel.append(head);

  const box = document.createElement('div');
  box.className = 'chart-box';
  const canvas = document.createElement('canvas');
  box.append(canvas);
  panel.append(box);

  const legend = document.createElement('div');
  legend.className = 'legend';
  panel.append(legend);

  const series = loggers.map((logger) => {
    const color = colorFor(indexOf.get(logger.id));
    const stamps = logger.series.timestamps;
    const values = logger.series[channel] || [];
    legend.insertAdjacentHTML(
      'beforeend',
      `<span><i style="background:${color}"></i>${logger.name}</span>`
    );
    return {
      name: logger.name,
      color,
      points: stamps.map((t, i) => [Date.parse(t), values[i] ?? null]),
    };
  });

  // Only draw the limit band when every logger agrees on it, otherwise it
  // would be misleading to show a single band behind mixed series.
  let limits = null;
  if (channel === 'temperature') {
    const bands = loggers.map((l) => {
      const s = l.stats[channel];
      return s ? `${s.limit_low}|${s.limit_high}` : 'x';
    });
    const first = loggers[0].stats[channel];
    if (bands.every((b) => b === bands[0]) && first && (first.limit_low !== null || first.limit_high !== null)) {
      limits = { low: first.limit_low, high: first.limit_high };
      head.insertAdjacentHTML(
        'beforeend',
        `<span class="muted tiny">limits ${fmt(first.limit_low, 1)} – ${fmt(first.limit_high, 1)} ${unit}</span>`
      );
    }
  }

  const chart = new TimeChart(canvas);
  state.charts.push(chart);
  chart.setData({ series, limits, unit });
  return panel;
}

/* ---------------- export ---------------- */

async function exportWorkbook() {
  const button = el('exportBtn');
  button.disabled = true;
  button.textContent = 'Building…';
  try {
    const response = await api('/api/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...currentQuery(), title: 'Temperature', include_full: true }),
    });
    const blob = await response.blob();
    const disposition = response.headers.get('Content-Disposition') || '';
    const match = /filename="([^"]+)"/.exec(disposition);
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = match ? match[1] : 'datalogger-report.xlsx';
    link.click();
    URL.revokeObjectURL(url);
    toast('Workbook downloaded.');
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
    button.textContent = 'Export Excel';
  }
}

/* ---------------- wiring ---------------- */

const dropzone = el('dropzone');
const fileInput = el('fileInput');

dropzone.onclick = () => fileInput.click();
fileInput.onchange = () => { upload(fileInput.files); fileInput.value = ''; };

['dragenter', 'dragover'].forEach((event) =>
  dropzone.addEventListener(event, (e) => {
    e.preventDefault();
    dropzone.classList.add('over');
  })
);
['dragleave', 'drop'].forEach((event) =>
  dropzone.addEventListener(event, (e) => {
    e.preventDefault();
    dropzone.classList.remove('over');
  })
);
dropzone.addEventListener('drop', (e) => upload(e.dataTransfer.files));

document.querySelectorAll('#presets button').forEach((button) => {
  button.onclick = () => { applyPreset(button.dataset.preset); refresh(); };
});
['startInput', 'endInput'].forEach((id) => {
  el(id).onchange = () => {
    state.preset = null;
    document.querySelectorAll('#presets button').forEach((b) => b.classList.remove('on'));
  };
});

el('applyBtn').onclick = refresh;
el('exportBtn').onclick = exportWorkbook;
el('clearAll').onclick = () => {
  if (!confirm('Remove every loaded file?')) return;
  state.datasets = [];
  renderLoggers();
  updateCoverage();
  refresh();
};

renderLoggers();
updateCoverage();
