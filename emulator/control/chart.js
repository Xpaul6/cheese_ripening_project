const timeLabel = new Intl.DateTimeFormat("ru-RU", {
  timeZone: "UTC", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
});

export function drawChart(canvas, series, key, minKey, maxKey) {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return;
  const scale = window.devicePixelRatio || 1;
  canvas.width = width * scale;
  canvas.height = height * scale;
  const ctx = canvas.getContext("2d");
  ctx.scale(scale, scale);
  ctx.font = "11px system-ui";
  ctx.fillStyle = "#4b625d";

  if (!series || !series.points.length) {
    ctx.fillText("Нет показаний за этот период", 12, 24);
    return;
  }

  const left = 31, top = 14, right = width - 8, bottom = height - 23;
  const start = Date.parse(series.from);
  const end = Date.parse(series.to);
  const duration = Math.max(60_000, end - start);
  const points = series.points.filter(point => !point.is_anomaly);
  const values = points.map(point => point[key]);
  for (const regime of series.regimes) values.push(regime[minKey], regime[maxKey]);
  const low = Math.floor(values.length ? Math.min(...values) - 0.5 : 0);
  const high = Math.ceil(values.length ? Math.max(...values) + 0.5 : 1);
  const x = value => left + (value - start) * (right - left) / duration;
  const y = value => bottom - (value - low) * (bottom - top) / (high - low);

  ctx.textAlign = "right";
  for (let tick = 0; tick <= 4; tick += 1) {
    const value = low + (high - low) * tick / 4;
    ctx.strokeStyle = "#d7e1dc";
    ctx.beginPath();
    ctx.moveTo(left, y(value));
    ctx.lineTo(right, y(value));
    ctx.stroke();
    ctx.fillText(value.toLocaleString("ru-RU", { maximumFractionDigits: 1 }), left - 5, y(value) + 4);
  }
  ctx.textAlign = "left";
  ctx.fillText(timeLabel.format(new Date(start)), left, height - 5);
  if (end > start) {
    ctx.textAlign = "right";
    ctx.fillText(timeLabel.format(new Date(end)), right, height - 5);
  }

  ctx.save();
  ctx.beginPath();
  ctx.rect(left, 0, right - left, bottom + 1);
  ctx.clip();
  ctx.strokeStyle = "#956417";
  ctx.setLineDash([5, 4]);
  for (const [index, regime] of series.regimes.entries()) {
    const next = series.regimes[index + 1];
    const from = Math.max(start, Date.parse(regime.valid_from));
    const through = next ? Math.min(end, Date.parse(next.valid_from)) : start + duration;
    for (const bound of [minKey, maxKey]) {
      ctx.beginPath();
      ctx.moveTo(x(from), y(regime[bound]));
      ctx.lineTo(x(through), y(regime[bound]));
      ctx.stroke();
    }
  }

  ctx.setLineDash([]);
  ctx.strokeStyle = "#087463";
  ctx.fillStyle = "#087463";
  ctx.lineWidth = 2;
  let previous = null;
  for (const point of points) {
    const timestamp = Date.parse(point.ts);
    const horizontal = x(timestamp);
    const vertical = y(point[key]);
    if (previous && timestamp - previous.timestamp <= series.step * 90_000) {
      ctx.beginPath();
      ctx.moveTo(previous.horizontal, previous.vertical);
      ctx.lineTo(horizontal, vertical);
      ctx.stroke();
    }
    ctx.fillRect(horizontal - 1, vertical - 1, 3, 3);
    previous = { timestamp, horizontal, vertical };
  }

  ctx.fillStyle = "#b53346";
  for (const point of series.points.filter(point => point.is_anomaly)) {
    const horizontal = x(Date.parse(point.ts));
    ctx.beginPath();
    ctx.moveTo(horizontal, 3);
    ctx.lineTo(horizontal - 4, 10);
    ctx.lineTo(horizontal + 4, 10);
    ctx.fill();
  }
  ctx.restore();
}
