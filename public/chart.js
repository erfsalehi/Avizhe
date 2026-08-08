/* Minimal time-series line chart on a canvas.
 *
 * Hand-rolled rather than pulled from a CDN so the app keeps working with no
 * network access, which matters for a tool that runs on a validation PC. */

const AXIS = '#94a3b8';
const GRID = 'rgba(148, 163, 184, 0.18)';
const TEXT = '#cbd5e1';

function niceStep(range, target) {
  const rough = range / Math.max(target, 1);
  const power = Math.pow(10, Math.floor(Math.log10(rough)));
  const scaled = rough / power;
  const step = scaled >= 5 ? 10 : scaled >= 2 ? 5 : scaled >= 1 ? 2 : 1;
  return step * power;
}

function formatTime(ms, span) {
  const d = new Date(ms);
  const pad = (n) => String(n).padStart(2, '0');
  if (span > 5 * 86400e3) return `${d.getMonth() + 1}/${d.getDate()}`;
  if (span > 86400e3) return `${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function formatStamp(ms) {
  const d = new Date(ms);
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ` +
         `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export class TimeChart {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.series = [];
    this.limits = null;
    this.unit = '';
    this.hover = null;
    this.pad = { top: 16, right: 18, bottom: 34, left: 56 };

    canvas.addEventListener('mousemove', (e) => {
      const rect = canvas.getBoundingClientRect();
      this.hover = { x: e.clientX - rect.left, y: e.clientY - rect.top };
      this.draw();
    });
    canvas.addEventListener('mouseleave', () => { this.hover = null; this.draw(); });

    // A ResizeObserver rather than a window resize listener: it also fires once
    // the element first gets a real size, so the chart draws correctly even
    // when it is created before layout has settled.
    this._observer = new ResizeObserver(() => this.draw());
    this._observer.observe(canvas);
  }

  destroy() { this._observer.disconnect(); }

  setData({ series, limits, unit }) {
    this.series = series.filter((s) => s.points.length);
    this.limits = limits || null;
    this.unit = unit || '';
    this.draw();
  }

  /* Map data space -> pixel space, recomputed on every draw so the chart
   * follows its container without needing an explicit resize call. */
  _geometry(width, height) {
    let xMin = Infinity, xMax = -Infinity, yMin = Infinity, yMax = -Infinity;
    for (const s of this.series) {
      for (const [x, y] of s.points) {
        if (x < xMin) xMin = x;
        if (x > xMax) xMax = x;
        if (y === null) continue;
        if (y < yMin) yMin = y;
        if (y > yMax) yMax = y;
      }
    }
    if (this.limits) {
      if (this.limits.low !== null && this.limits.low !== undefined) yMin = Math.min(yMin, this.limits.low);
      if (this.limits.high !== null && this.limits.high !== undefined) yMax = Math.max(yMax, this.limits.high);
    }
    if (!isFinite(xMin)) return null;
    if (xMax === xMin) xMax = xMin + 1;
    if (yMax === yMin) { yMin -= 1; yMax += 1; }

    const padY = (yMax - yMin) * 0.08;
    yMin -= padY;
    yMax += padY;

    const { top, right, bottom, left } = this.pad;
    const plotW = width - left - right;
    const plotH = height - top - bottom;
    return {
      xMin, xMax, yMin, yMax, plotW, plotH, left, top,
      sx: (x) => left + ((x - xMin) / (xMax - xMin)) * plotW,
      sy: (y) => top + plotH - ((y - yMin) / (yMax - yMin)) * plotH,
      ix: (px) => xMin + ((px - left) / plotW) * (xMax - xMin),
    };
  }

  draw() {
    const canvas = this.canvas;
    const rect = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const width = Math.max(rect.width, 200);
    const height = Math.max(rect.height, 140);
    canvas.width = width * dpr;
    canvas.height = height * dpr;

    const ctx = this.ctx;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    const g = this._geometry(width, height);
    if (!g) {
      ctx.fillStyle = TEXT;
      ctx.font = '13px system-ui, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('No data in this range', width / 2, height / 2);
      return;
    }

    // limit band
    if (this.limits && this.limits.low != null && this.limits.high != null) {
      const yTop = g.sy(this.limits.high);
      const yBottom = g.sy(this.limits.low);
      ctx.fillStyle = 'rgba(34, 197, 94, 0.08)';
      ctx.fillRect(g.left, yTop, g.plotW, yBottom - yTop);
      ctx.strokeStyle = 'rgba(34, 197, 94, 0.5)';
      ctx.setLineDash([5, 4]);
      ctx.lineWidth = 1;
      for (const y of [yTop, yBottom]) {
        ctx.beginPath();
        ctx.moveTo(g.left, y);
        ctx.lineTo(g.left + g.plotW, y);
        ctx.stroke();
      }
      ctx.setLineDash([]);
    }

    // grid + axes
    ctx.font = '11px system-ui, sans-serif';
    ctx.fillStyle = TEXT;
    ctx.strokeStyle = GRID;
    ctx.lineWidth = 1;

    const yStep = niceStep(g.yMax - g.yMin, 5);
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';
    for (let v = Math.ceil(g.yMin / yStep) * yStep; v <= g.yMax; v += yStep) {
      const y = Math.round(g.sy(v)) + 0.5;
      ctx.beginPath();
      ctx.moveTo(g.left, y);
      ctx.lineTo(g.left + g.plotW, y);
      ctx.stroke();
      ctx.fillText(v.toFixed(yStep < 1 ? 1 : 0), g.left - 8, y);
    }

    const span = g.xMax - g.xMin;
    const ticks = Math.max(2, Math.min(7, Math.floor(g.plotW / 90)));
    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    for (let i = 0; i <= ticks; i++) {
      const value = g.xMin + (span * i) / ticks;
      const x = Math.round(g.sx(value)) + 0.5;
      ctx.strokeStyle = GRID;
      ctx.beginPath();
      ctx.moveTo(x, g.top);
      ctx.lineTo(x, g.top + g.plotH);
      ctx.stroke();
      ctx.fillStyle = TEXT;
      ctx.fillText(formatTime(value, span), x, g.top + g.plotH + 8);
    }

    ctx.strokeStyle = AXIS;
    ctx.beginPath();
    ctx.moveTo(g.left + 0.5, g.top);
    ctx.lineTo(g.left + 0.5, g.top + g.plotH + 0.5);
    ctx.lineTo(g.left + g.plotW, g.top + g.plotH + 0.5);
    ctx.stroke();

    // series
    ctx.lineWidth = 1.6;
    ctx.lineJoin = 'round';
    for (const s of this.series) {
      ctx.strokeStyle = s.color;
      ctx.beginPath();
      let pen = false;
      for (const [x, y] of s.points) {
        if (y === null) { pen = false; continue; }
        const px = g.sx(x);
        const py = g.sy(y);
        if (!pen) { ctx.moveTo(px, py); pen = true; } else { ctx.lineTo(px, py); }
      }
      ctx.stroke();
    }

    if (this.hover) this._drawHover(g, width, height);
  }

  _drawHover(g, width, height) {
    const { x } = this.hover;
    if (x < g.left || x > g.left + g.plotW) return;
    const target = g.ix(x);
    const ctx = this.ctx;

    const readings = [];
    for (const s of this.series) {
      let best = null;
      let bestGap = Infinity;
      for (const [px, py] of s.points) {
        if (py === null) continue;
        const gap = Math.abs(px - target);
        if (gap < bestGap) { bestGap = gap; best = [px, py]; }
      }
      if (best) readings.push({ name: s.name, color: s.color, x: best[0], y: best[1] });
    }
    if (!readings.length) return;

    const anchorX = g.sx(readings[0].x);
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.6)';
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    ctx.moveTo(anchorX, g.top);
    ctx.lineTo(anchorX, g.top + g.plotH);
    ctx.stroke();
    ctx.setLineDash([]);

    for (const r of readings) {
      ctx.fillStyle = r.color;
      ctx.beginPath();
      ctx.arc(g.sx(r.x), g.sy(r.y), 3, 0, Math.PI * 2);
      ctx.fill();
    }

    readings.sort((a, b) => b.y - a.y);
    const lines = readings.slice(0, 8);
    ctx.font = '11px system-ui, sans-serif';
    const header = formatStamp(readings[0].x);
    const boxW = Math.max(
      ctx.measureText(header).width,
      ...lines.map((r) => ctx.measureText(`${r.name}  ${r.y.toFixed(1)}${this.unit}`).width + 14)
    ) + 18;
    const boxH = 20 + lines.length * 15;
    let boxX = anchorX + 12;
    if (boxX + boxW > width - 4) boxX = anchorX - boxW - 12;
    let boxY = Math.min(Math.max(this.hover.y - boxH / 2, 4), height - boxH - 4);

    ctx.fillStyle = 'rgba(15, 23, 42, 0.94)';
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.35)';
    ctx.beginPath();
    ctx.roundRect(boxX, boxY, boxW, boxH, 6);
    ctx.fill();
    ctx.stroke();

    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = '#94a3b8';
    ctx.fillText(header, boxX + 9, boxY + 12);
    lines.forEach((r, i) => {
      const y = boxY + 27 + i * 15;
      ctx.fillStyle = r.color;
      ctx.fillRect(boxX + 9, y - 3, 7, 7);
      ctx.fillStyle = '#e2e8f0';
      ctx.fillText(`${r.name}  ${r.y.toFixed(1)}${this.unit}`, boxX + 22, y);
    });
  }
}
