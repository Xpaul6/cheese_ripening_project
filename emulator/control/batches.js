import { drawChart } from "./chart.js";

const cameraSelect = document.querySelector("#history-camera");
const list = document.querySelector("#camera-batches");
const dialog = document.querySelector("#batch-dialog");
const form = document.querySelector("#batch-form");
const title = document.querySelector("#batch-title");
const error = document.querySelector("#batch-error");
const content = document.querySelector("#batch-content");
const stats = document.querySelector("#batch-stats");
const stays = document.querySelector("#batch-stays");
const temperature = document.querySelector("#batch-temperature");
const humidity = document.querySelector("#batch-humidity");
const alerts = document.querySelector("#batch-alerts");
const predictionStatus = document.querySelector("#batch-prediction-status");
const predictionStats = document.querySelector("#batch-prediction-stats");
const predictionFactors = document.querySelector("#batch-prediction-factors");
const date = new Intl.DateTimeFormat("ru-RU", {
  timeZone: "UTC", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
});
let batch = null;
let viewVersion = 0;
let listVersion = 0;
let latestList = "";
let modelNow = null;
let refreshing = false;
const readyDate = new Intl.DateTimeFormat("ru-RU", {
  timeZone: "UTC", day: "numeric", month: "long", year: "numeric",
});

function renderPrediction(data) {
  const prediction = data.prediction;
  predictionStatus.textContent = data.prediction_message || "Ожидается автоматический расчёт.";
  if (prediction && data.prediction_status !== "ready") {
    predictionStatus.textContent += " Показан последний сохранённый прогноз.";
  }
  predictionStatus.className = data.prediction_status === "error" || data.prediction_status === "stale" ? "prediction-warning" : "hint";
  predictionStats.replaceChildren();
  predictionFactors.replaceChildren();
  if (!prediction) return;
  const riskNames = { low: "Низкий", medium: "Средний", high: "Высокий" };
  const fields = [
    ["Ожидаемая готовность", readyDate.format(new Date(`${prediction.ready_date}T00:00:00Z`))],
    ["Осталось", `${prediction.days_left} сут.`],
    ["Риск брака", riskNames[prediction.risk_level]],
    ["Расчёт на", `${date.format(new Date(prediction.computed_at))} UTC`],
  ];
  for (const [name, value] of fields) {
    const item = label("div", "");
    item.append(label("dt", name), label("dd", value));
    predictionStats.append(item);
  }
  for (const factor of prediction.top_factors) {
    const value = Number.isFinite(factor.value) ? ` · ${factor.value.toLocaleString("ru-RU", { maximumFractionDigits: 1 })} ${factor.unit || ""}` : "";
    const direction = factor.impact > 0 ? "повышает риск" : factor.impact < 0 ? "снижает риск" : "без влияния";
    predictionFactors.append(label("li", `${factor.label || factor.feature}${value} · ${direction}`));
  }
}

function label(tag, text) {
  const item = document.createElement(tag);
  item.textContent = text;
  return item;
}

async function api(path, body) {
  const response = await fetch(path, body ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : { cache: "no-store" });
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Ошибка запроса");
  return result;
}

export function updateBatchClock(timestamp) {
  modelNow = timestamp;
}

export async function refreshBatchList() {
  const version = ++listVersion;
  const camera = cameraSelect.value;
  document.querySelector("#register-batch").disabled = !camera;
  if (!camera) {
    latestList = "";
    list.replaceChildren(label("li", "Нет активных камер"));
    return;
  }
  try {
    const rows = await api(`/demo/cameras/${camera}/batches`);
    if (version !== listVersion) return;
    const signature = JSON.stringify([camera, rows.map(row => [row.id, row.number])]);
    if (signature === latestList) return;
    latestList = signature;
    list.replaceChildren(...(rows.length ? rows.map(row => {
      const item = label("li", "");
      const button = label("button", row.number);
      button.addEventListener("click", () => void openBatch(row.id));
      item.append(button);
      return item;
    }) : [label("li", "В камере пока нет партий")]));
  } catch (reason) {
    if (version !== listVersion) return;
    latestList = "";
    list.replaceChildren(label("li", reason.message));
  }
}

function renderHistory() {
  const series = batch?.history[Number(stays.value)];
  drawChart(temperature, series, "temperature", "temp_min", "temp_max");
  drawChart(humidity, series, "humidity", "rh_min", "rh_max");
}

function renderBatch(data) {
  const selected = batch?.id === data.id ? stays.value : null;
  batch = data;
  title.textContent = `Партия ${data.number}`;
  content.hidden = false;
  form.hidden = true;
  const fields = [
    ["Вид сыра", data.cheese_type],
    ["Возраст", `${data.age_days.toLocaleString("ru-RU", { maximumFractionDigits: 2 })} сут.`],
    ["Период созревания", data.aging_period],
    ["Вне режима", `${data.time_out_of_regime_minutes} мин`],
    ["Масса при закладке", `${data.initial_mass} кг`],
    ["Жир", `${data.milk_fat} %`],
    ["Белок", `${data.milk_protein} %`],
    ["Кислотность", `${data.milk_acidity} °Т`],
  ];
  stats.replaceChildren(...fields.map(([name, value]) => {
    const field = label("div", "");
    field.append(label("dt", name), label("dd", value));
    return field;
  }));
  stays.replaceChildren(...data.history.map((series, index) => {
    const option = label("option", `Камера ${series.camera_id} · ${date.format(new Date(series.from))} UTC`);
    option.value = index;
    return option;
  }));
  stays.selectedIndex = selected !== null && Number(selected) < data.history.length
    ? Number(selected) : data.history.length - 1;
  alerts.replaceChildren(...(data.alerts.length ? data.alerts.map(item => {
    const parameters = { temperature: "Температура", humidity: "Влажность", no_data: "Нет данных" };
    const severity = item.level === "critical" ? "критическое" : "предупреждение";
    return label("li", `${date.format(new Date(item.started_at))} UTC · камера ${item.camera_id} · ${parameters[item.parameter]} · ${severity}`);
  }) : [label("li", "Оповещений пока нет")]));
  renderHistory();
  renderPrediction(data);
}

async function openBatch(id) {
  const version = ++viewVersion;
  batch = null;
  content.hidden = true;
  form.hidden = true;
  title.textContent = "Карточка партии";
  error.textContent = "";
  dialog.showModal();
  try {
    const data = await api(`/demo/batches/${id}`);
    if (version === viewVersion) renderBatch(data);
  } catch (reason) {
    if (version === viewVersion) error.textContent = reason.message;
  }
}

document.querySelector("#register-batch").addEventListener("click", () => {
  viewVersion += 1;
  batch = null;
  form.reset();
  const recent = modelNow ? new Date(modelNow) : new Date();
  form.elements.started_at.value = recent.toISOString().slice(0, 16);
  form.elements.started_at.max = form.elements.started_at.value;
  title.textContent = "Регистрация партии";
  error.textContent = "";
  content.hidden = true;
  form.hidden = false;
  dialog.showModal();
});

form.addEventListener("submit", async event => {
  event.preventDefault();
  const version = viewVersion;
  const data = Object.fromEntries(new FormData(form));
  data.camera_id = Number(cameraSelect.value);
  for (const key of ["initial_mass", "milk_fat", "milk_protein", "milk_acidity"]) {
    data[key] = Number(data[key]);
  }

  const button = form.querySelector("button");
  button.disabled = true;
  error.textContent = "";
  try {
    const started = new Date(`${data.started_at}Z`);
    if (!Number.isFinite(started.getTime())) throw new Error("Укажите фактическую дату закладки");
    data.started_at = started.toISOString();
    const saved = await api("/demo/batches", data);
    if (version === viewVersion) renderBatch(saved);
    void refreshBatchList();
  } catch (reason) {
    if (version === viewVersion) error.textContent = reason.message;
  } finally {
    button.disabled = false;
  }
});

dialog.addEventListener("close", () => { viewVersion += 1; batch = null; });
stays.addEventListener("change", renderHistory);
new ResizeObserver(renderHistory).observe(temperature);

// Refresh only the visible card, also when telemetry is paused or ML recovers.
setInterval(async () => {
  if (!dialog.open || !batch || !form.hidden || refreshing || document.hidden) return;
  refreshing = true;
  const id = batch.id;
  const version = viewVersion;
  try {
    const data = await api(`/demo/batches/${id}`);
    if (version === viewVersion && dialog.open) {
      renderBatch(data);
      error.textContent = "";
    }
  } catch (reason) {
    if (version === viewVersion) error.textContent = reason.message;
  } finally {
    refreshing = false;
  }
}, 2500);
