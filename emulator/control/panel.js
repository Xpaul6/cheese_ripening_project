import { drawChart } from "./chart.js";
import { refreshBatchList, updateBatchClock } from "./batches.js";
import "./settings.js";

const statuses = {
  ok: "Норма",
  warning: "Предупреждение",
  critical: "Критическое",
  no_data: "Нет данных",
};
const alertStatuses = {
  new: "Новое",
  acked: "В работе",
  closed: "Закрыто",
};
const commandNames = {
  cool: "Охлаждение",
  heat: "Нагрев",
  humidify: "Увлажнение",
  dehumidify: "Осушение",
};
const bounds = {
  temp_min: ["°C", "ниже нижней границы"],
  temp_max: ["°C", "выше верхней границы"],
  rh_min: ["%", "ниже нижней границы"],
  rh_max: ["%", "выше верхней границы"],
};
const parameters = { temperature: "Температура", humidity: "Влажность", no_data: "Нет данных" };
const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });
const time = new Intl.DateTimeFormat("ru-RU", {
  timeZone: "UTC", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
});

const cameras = document.querySelector("#cameras");
const alerts = document.querySelector("#alerts");
const alertDialog = document.querySelector("#alert-dialog");
const alertTitle = document.querySelector("#alert-dialog-title");
const alertDialogStatus = document.querySelector("#alert-dialog-status");
const alertTimes = document.querySelector("#alert-dialog-times");
const alertComments = document.querySelector("#alert-comments");
const commentForm = document.querySelector("#alert-comment-form");
const commentInput = document.querySelector("#alert-comment");
const sendCommentButton = document.querySelector("#send-alert-comment");
const leaveAlertButton = document.querySelector("#leave-alert");
const ackButton = document.querySelector("#ack-alert");
const closeButton = document.querySelector("#close-alert");
const alertError = document.querySelector("#alert-error");
const connection = document.querySelector("#connection");
const telemetryToggle = document.querySelector("#toggle-telemetry");
const streamState = document.querySelector("#stream-state");
const receipt = document.querySelector("#receipt");
const error = document.querySelector("#error");
const history = document.querySelector("#history");
const historyCamera = document.querySelector("#history-camera");
const historyPeriod = document.querySelector("#history-period");
const historyStatus = document.querySelector("#history-status");
const commands = document.querySelector("#commands");
const temperaturePlot = document.querySelector("#temperature-plot");
const humidityPlot = document.querySelector("#humidity-plot");
const buttons = [...document.querySelectorAll("[data-scenario]")];
let pending = false;
let connected = false;
let snapshotVersion = 0;
let historyVersion = 0;
let series = null;
let alertSnapshot = "";
let selectedAlert = null;
let alertPending = false;
let telemetryRunning = null;
let streamTimer = null;

function element(tag, value = "", className = "") {
  const node = document.createElement(tag);
  node.textContent = value;
  node.className = className;
  return node;
}

async function request(path, method = "GET", body) {
  const options = { method, cache: "no-store" };
  if (body !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Ошибка запроса");
  return result;
}

function measured(value, unit) {
  return value == null ? "—" : `${number.format(value)} ${unit}`;
}

function cameraCard(camera) {
  const card = element("article", "", `camera ${camera.status}`);
  const heading = element("div", "", "camera-heading");
  heading.append(element("h3", camera.name), element("span", statuses[camera.status], `status ${camera.status}`));
  const values = element("dl", "", "measurements");
  for (const [label, value] of [
    ["Температура", measured(camera.temperature, "°C")],
    ["Влажность", measured(camera.humidity, "%")],
  ]) {
    const pair = element("div");
    pair.append(element("dt", label), element("dd", value));
    values.append(pair);
  }
  card.append(heading, values);
  card.append(element("p", `Активные партии: ${camera.batches_count}`, "hint"));
  if (camera.regime) {
    const { temp_min, temp_max, rh_min, rh_max } = camera.regime;
    card.append(element("p", `Режим: ${temp_min}–${temp_max} °C · ${rh_min}–${rh_max} %`, "hint"));
  }
  return card;
}

function alertRow(alert) {
  const row = element("li");
  const heading = element("div", "", "alert-heading");
  heading.append(
    element("strong", `Камера ${alert.camera_id} · ${parameters[alert.parameter]}`),
    element("span", statuses[alert.level], `status ${alert.level}`),
  );
  const condition = alert.ended_at ? "Отклонение завершено" : "Отклонение продолжается";
  const details = [time.format(new Date(alert.started_at)), alertStatuses[alert.status], condition];
  if (alert.violated_bound && alert.value != null) {
    const [unit, direction] = bounds[alert.violated_bound];
    details.push(`${measured(alert.value, unit)} · ${direction}`);
  }
  row.append(heading, element("p", details.join(" · "), "hint"));
  if (alert.comment) row.append(element("p", alert.comment, "alert-comment-preview"));
  const button = element("button", "Открыть оповещение", "open-alert");
  button.type = "button";
  button.dataset.alertId = alert.id;
  button.addEventListener("click", () => openAlert(alert));
  row.append(button);
  return row;
}

function renderAlertDialog() {
  const alert = selectedAlert;
  alertTitle.textContent = `Камера ${alert.camera_id} · ${parameters[alert.parameter]}`;
  alertDialogStatus.textContent = alertStatuses[alert.status];
  const moments = [`Начало ${time.format(new Date(alert.started_at))}`];
  if (alert.ended_at) moments.push(`Отклонение завершено ${time.format(new Date(alert.ended_at))}`);
  if (alert.acked_at) moments.push(`Принято ${time.format(new Date(alert.acked_at))}`);
  if (alert.closed_at) moments.push(`Закрыто ${time.format(new Date(alert.closed_at))}`);
  alertTimes.textContent = moments.join(" · ");
  const rows = alert.comments.map(comment => {
    const row = element("li");
    row.append(element("p", comment.text, "comment-text"));
    if (comment.created_at) {
      row.append(element("p", time.format(new Date(comment.created_at)), "hint"));
    }
    return row;
  });
  alertComments.replaceChildren(...(rows.length ? rows : [element("li", "Комментариев пока нет", "hint")]));

  leaveAlertButton.disabled = alertPending;
  ackButton.disabled = alertPending || alert.status !== "new";
  closeButton.disabled = alertPending || alert.status === "closed";
  sendCommentButton.disabled = alertPending;
  commentInput.disabled = alertPending;
}

function openAlert(alert) {
  selectedAlert = alert;
  commentInput.value = "";
  alertError.textContent = "";
  renderAlertDialog();
  alertDialog.showModal();
}

async function applyAlertAction(action, body) {
  if (alertPending || !selectedAlert) return;
  alertPending = true;
  snapshotVersion += 1;
  alertError.textContent = "";
  renderAlertDialog();
  try {
    selectedAlert = await request(`/demo/alerts/${selectedAlert.id}/${action}`, "POST", body);
    if (action === "comments") commentInput.value = "";
    await refresh();
  } catch (reason) {
    alertError.textContent = reason.message;
    await refresh();
  } finally {
    alertPending = false;
    renderAlertDialog();
  }
}

leaveAlertButton.addEventListener("click", () => alertDialog.close());
alertDialog.addEventListener("cancel", event => {
  if (alertPending) event.preventDefault();
});
alertDialog.addEventListener("close", () => {
  const button = alerts.querySelector(`[data-alert-id="${selectedAlert?.id}"]`);
  if (button) button.focus();
  selectedAlert = null;
});
ackButton.addEventListener("click", () => applyAlertAction("ack"));
closeButton.addEventListener("click", () => applyAlertAction("close"));
commentForm.addEventListener("submit", event => {
  event.preventDefault();
  const comment = commentInput.value.trim();
  if (!comment) {
    alertError.textContent = "Введите текст комментария";
    return;
  }
  void applyAlertAction("comments", { text: comment });
});

function commandRow(command) {
  const row = element("li");
  const heading = element("div", "", "alert-heading");
  const state = command.released_at ? "Снята" : "Активна";
  const delivered = command.released_at ? command.released_delivered : command.issued_delivered;
  heading.append(
    element("strong", commandNames[command.type]),
    element("span", delivered ? state : `${state} · ожидает доставки`, "status"),
  );
  const moments = [`Выдана ${time.format(new Date(command.issued_at))}`];
  if (command.released_at) moments.push(`Снята ${time.format(new Date(command.released_at))}`);
  row.append(heading, element("p", moments.join(" · "), "hint"));
  return row;
}

function renderCharts() {
  drawChart(temperaturePlot, series, "temperature", "temp_min", "temp_max");
  drawChart(humidityPlot, series, "humidity", "rh_min", "rh_max");
}

async function refreshHistory() {
  if (!history.open || !historyCamera.value) return;
  const version = ++historyVersion;
  try {
    const data = await request(`/demo/cameras/${historyCamera.value}?period=${historyPeriod.value}`);
    if (version !== historyVersion) return;
    series = data;
    if (data.to) updateBatchClock(data.to);
    historyStatus.textContent = `Модельное время UTC · шаг ${data.step} мин`;
    const rows = data.commands.map(commandRow);
    commands.replaceChildren(...(rows.length ? rows : [element("li", "Команд пока нет", "hint")]));
    renderCharts();
    void refreshBatchList();
  } catch (reason) {
    if (version === historyVersion) historyStatus.textContent = reason.message;
  }
}

function changeHistory() {
  historyVersion += 1;
  series = null;
  void refreshBatchList();
  commands.replaceChildren();
  historyStatus.textContent = historyCamera.value ? "Загружаем историю…" : "Нет активных камер";
  renderCharts();
  void refreshHistory();
}

history.addEventListener("toggle", () => {
  if (history.open) changeHistory();
  else historyVersion += 1;
});
historyCamera.addEventListener("change", changeHistory);
historyPeriod.addEventListener("change", changeHistory);
new ResizeObserver(renderCharts).observe(temperaturePlot);

function updateCameraPicker(rows) {
  const preferred = historyCamera.value;
  const ordered = [...rows].sort((a, b) => a.id - b.id);
  if (Array.from(historyCamera.options).every((option, i) => option.value === String(ordered[i]?.id)
    && option.textContent === ordered[i]?.name) && historyCamera.options.length === ordered.length) return;
  historyCamera.replaceChildren(...ordered.map(camera => {
    const option = element("option", camera.name);
    option.value = camera.id;
    return option;
  }));
  if (ordered.some(camera => String(camera.id) === preferred)) historyCamera.value = preferred;
  else if (history.open) changeHistory();
}

async function refreshTelemetryMode() {
  try {
    const mode = await request("/demo/telemetry");
    telemetryRunning = mode.running;
    telemetryToggle.textContent = telemetryRunning ? "Остановить поток показаний" : "Возобновить поток показаний";
    telemetryToggle.disabled = false;
  } catch (reason) {
    error.textContent = reason.message;
  }
}

telemetryToggle.addEventListener("click", async () => {
  telemetryToggle.disabled = true;
  try {
    await request("/demo/telemetry", "PUT", { running: !telemetryRunning });
    await refreshTelemetryMode();
  } catch (reason) {
    error.textContent = reason.message;
    telemetryToggle.disabled = false;
  }
});

function updateButtons() {
  buttons.forEach(button => { button.disabled = pending || !connected; });
}

async function refresh() {
  const version = ++snapshotVersion;
  try {
    const data = await request("/demo/snapshot");
    if (version !== snapshotVersion) return;
    const cards = data.cameras.map(cameraCard);
    cameras.replaceChildren(...(cards.length ? cards : [element("p", "Нет активных камер", "hint")]));
    updateCameraPicker(data.cameras);
    const renderedAlerts = JSON.stringify(data.alerts);
    if (renderedAlerts !== alertSnapshot) {
      alertSnapshot = renderedAlerts;
      const rows = data.alerts.map(alertRow);
      alerts.replaceChildren(...(rows.length ? rows : [element("li", "Оповещений пока нет", "hint")]));
      if (selectedAlert) {
        const current = data.alerts.find(alert => alert.id === selectedAlert.id);
        if (current) {
          selectedAlert = current;
          renderAlertDialog();
        }
      }
    }
    if (!connected) error.textContent = "";
    connected = true;
    connection.textContent = "Backend подключён";
  } catch (reason) {
    if (version !== snapshotVersion) return;
    connected = false;
    connection.textContent = "Backend недоступен";
    error.textContent = reason.message;
  }
}

async function run(button) {
  if (pending) return;
  pending = true;
  snapshotVersion += 1;
  historyVersion += 1;
  updateButtons();
  error.textContent = "";
  try {
    const result = await request(`/demo/scenarios/${button.dataset.scenario}`, "POST");
    receipt.textContent = `Модельное время ${time.format(new Date(result.model_now))} UTC · принято ${result.accepted} · аномалий ${result.anomalies}`;
    await Promise.all([refresh(), refreshHistory()]);
  } catch (reason) {
    error.textContent = reason.message;
  } finally {
    pending = false;
    updateButtons();
  }
}

buttons.forEach(button => button.addEventListener("click", () => run(button)));
async function syncPanel() {
  if (pending) return;
  await Promise.all([refresh(), refreshHistory()]);
  updateButtons();
}

let live;

function connectStream() {
  const source = new EventSource("/demo/stream");
  live = source;
  source.addEventListener("open", () => { streamState.textContent = "SSE подключён"; });
  source.addEventListener("error", () => {
    streamState.textContent = "SSE переподключается";
    if (source.readyState === EventSource.CLOSED) {
      setTimeout(() => {
        if (live === source) connectStream();
      }, 3000);
    }
  });
  for (const event of ["snapshot", "reading", "camera_status", "alert"]) {
    source.addEventListener(event, () => {
      clearTimeout(streamTimer);
      streamTimer = setTimeout(syncPanel, 50);
    });
  }
}
connectStream();
setInterval(() => {
  if (live.readyState !== EventSource.OPEN) void syncPanel();
}, 2500);
void syncPanel();
void refreshTelemetryMode();
