const statuses = {
  ok: "Норма",
  warning: "Предупреждение",
  critical: "Критическое",
  no_data: "Нет данных",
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
const connection = document.querySelector("#connection");
const receipt = document.querySelector("#receipt");
const error = document.querySelector("#error");
const buttons = [...document.querySelectorAll("[data-scenario]")];
let pending = false;
let connected = false;
let snapshotVersion = 0;

function element(tag, value = "", className = "") {
  const node = document.createElement(tag);
  node.textContent = value;
  node.className = className;
  return node;
}

async function request(path, method = "GET") {
  const response = await fetch(path, { method, cache: "no-store" });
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
  const status = alert.status === "closed" ? "Закрыто" : "Активно";
  const details = [time.format(new Date(alert.started_at)), status];
  if (alert.violated_bound && alert.value != null) {
    const [unit, direction] = bounds[alert.violated_bound];
    details.push(`${measured(alert.value, unit)} · ${direction}`);
  }
  row.append(heading, element("p", details.join(" · "), "hint"));
  return row;
}

function updateButtons() {
  buttons.forEach(button => { button.disabled = pending || !connected; });
}

async function refresh() {
  const version = ++snapshotVersion;
  try {
    const data = await request("/demo/snapshot");
    if (version !== snapshotVersion) return;
    cameras.replaceChildren(...data.cameras.map(cameraCard));
    const rows = data.alerts.map(alertRow);
    alerts.replaceChildren(...(rows.length ? rows : [element("li", "Оповещений пока нет", "hint")]));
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
  updateButtons();
  error.textContent = "";
  try {
    const result = await request(`/demo/scenarios/${button.dataset.scenario}`, "POST");
    receipt.textContent = `Модельное время ${time.format(new Date(result.model_now))} UTC · принято ${result.accepted} · аномалий ${result.anomalies}`;
    await refresh();
  } catch (reason) {
    error.textContent = reason.message;
  } finally {
    pending = false;
    updateButtons();
  }
}

buttons.forEach(button => button.addEventListener("click", () => run(button)));
async function poll() {
  if (!pending) {
    await refresh();
    updateButtons();
  }
  setTimeout(poll, 2500);
}
poll();
