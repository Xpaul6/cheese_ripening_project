import { drawChart } from "./chart.js";

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const api = async (path, method = "GET", body) => {
  const response = await fetch(path, {
    method,
    cache: "no-store",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data;
  try {
    data = await response.json();
  } catch {
    throw new Error("Не удалось прочитать ответ сервиса. Повторите попытку.");
  }
  if (!response.ok) {
    const message = Array.isArray(data.detail)
      ? data.detail
          .map((item) => `${item.loc?.slice(1).join(".")}: ${item.msg}`)
          .join("; ")
      : data.detail;
    throw new Error(
      typeof message === "string"
        ? message
        : `Не удалось выполнить запрос (${response.status}).`,
    );
  }
  return data;
};
const el = (tag, text = "", cls = "") => {
  const n = document.createElement(tag);
  n.textContent = text;
  if (cls) n.className = cls;
  return n;
};
const num = (v, digits = 1) =>
  Number.isFinite(v)
    ? v.toLocaleString("ru-RU", { maximumFractionDigits: digits })
    : "—";
const date = (value) =>
  value
    ? new Date(value).toLocaleString("ru-RU", {
        timeZone: "UTC",
        day: "2-digit",
        month: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      })
    : "—";
const day = (value) =>
  value
    ? new Date(`${value}T00:00:00Z`).toLocaleDateString("ru-RU", {
        timeZone: "UTC",
        day: "numeric",
        month: "long",
        year: "numeric",
      })
    : "—";
const names = {
  ok: "В норме",
  warning: "Предупреждение",
  critical: "Критическое",
  no_data: "Нет данных",
  new: "Новое",
  acked: "В работе",
  closed: "Закрыто",
  active: "Созревает",
  ready: "Готова",
  shipped: "Отгружена",
  rejected: "Брак",
};
const parameter = {
  temperature: "Температура",
  humidity: "Влажность",
  no_data: "Нет данных",
};
const commandNames = {
  cool: "Охлаждение",
  heat: "Нагрев",
  humidify: "Увлажнение",
  dehumidify: "Осушение",
};
const badge = (status) =>
  el("span", names[status] || status, `badge ${status}`);
const empty = (text) => el("p", text, "empty");
const link = (text, href) => {
  const a = el("a", text);
  a.href = href;
  return a;
};
const button = (text, action, cls = "") => {
  const b = el("button", text, cls);
  b.type = "button";
  b.addEventListener("click", action);
  return b;
};
const fact = (name, value) => {
  const item = el("div");
  item.append(el("dt", name), el("dd", value));
  return item;
};
const state = {
  cameras: [],
  allCameras: [],
  alerts: [],
  clock: {},
  batch: null,
  route: {},
  role: "operator",
  settingsCamera: null,
  selectedAlert: null,
  telemetry: null,
};
let routeVersion = 0,
  snapshotVersion = 0,
  pageRequest = 0,
  mutation = false,
  alertBusy = false,
  chartData = null;
let batchStaySignature = "";

function table(headers, rows) {
  if (!rows.length) return empty("Записей пока нет");
  const t = el("table"),
    head = el("thead"),
    tr = el("tr"),
    body = el("tbody");
  headers.forEach((h) => tr.append(el("th", h)));
  head.append(tr);
  for (const cells of rows) {
    const row = el("tr");
    for (const [index, cell] of cells.entries()) {
      const td = el("td");
      td.dataset.label = headers[index];
      td.append(
        cell instanceof Node ? cell : document.createTextNode(String(cell)),
      );
      row.append(td);
    }
    body.append(row);
  }
  t.append(head, body);
  return t;
}
function metric(label, value, note) {
  const n = el("article", "", "metric");
  const strong = el("strong", value);
  if (String(value).length > 12) strong.classList.add("text-value");
  n.append(el("span", label), strong, el("small", note));
  return n;
}
function setMessage(id, text, success = false) {
  const node = $(id);
  node.textContent = text;
  node.classList.toggle("success", success);
}
function selectOptions(selector, rows, blank) {
  const select = $(selector),
    signature = JSON.stringify([rows, blank]);
  if (select.dataset.options === signature) return;
  const old = select.value;
  const options = rows.map(([value, name]) => {
    const o = el("option", name);
    o.value = value;
    return o;
  });
  if (blank !== undefined) {
    const option = el("option", blank);
    option.value = "";
    options.unshift(option);
  }
  select.replaceChildren(...options);
  if ([...select.options].some((o) => o.value === old)) select.value = old;
  select.dataset.options = signature;
}
function cameraName(id) {
  return (
    state.allCameras.find((c) => c.id === Number(id))?.name || `Камера ${id}`
  );
}
function roleControls() {
  const technologist = state.role === "technologist";
  $$('[data-action="register"]').forEach((b) => {
    b.disabled = !technologist || !state.cameras.length;
  });
  $$(".registration-role-hint").forEach((n) => {
    n.hidden = technologist;
  });
  $("#settings-role-hint").hidden = technologist;
  $$(
    "#regime-form input, #regime-form select, #regime-form button, #new-camera, #camera-toggle",
  ).forEach((n) => {
    n.disabled = !technologist || mutation;
  });
  $("#mass-form").hidden = state.role === "manager";
  if (state.selectedAlert) renderAlert();
}
function renderCameras() {
  $("#metrics").replaceChildren(
    metric(
      "Камеры хранения",
      String(state.cameras.length),
      "Подключены к системе",
    ),
    metric(
      "Требуют внимания",
      String(state.cameras.filter((c) => c.status !== "ok").length),
      "Отклонения и отсутствие данных",
    ),
    metric(
      "Активные партии",
      String(state.cameras.reduce((n, c) => n + c.batches_count, 0)),
      "В работающих камерах",
    ),
  );
  const cards = state.cameras.map((c) => {
    const card = el("article", "", `camera-card ${c.status}`),
      heading = el("div", "", "camera-heading"),
      readings = el("dl", "", "measurements");
    heading.append(el("h2", c.name), badge(c.status));
    readings.append(
      fact(
        "Температура",
        c.temperature == null ? "—" : `${num(c.temperature)} °C`,
      ),
      fact("Влажность", c.humidity == null ? "—" : `${num(c.humidity)} %`),
    );
    const meta = el("div", "", "camera-meta");
    meta.append(
      el(
        "span",
        c.regime
          ? `Режим ${num(c.regime.temp_min)}–${num(c.regime.temp_max)} °C`
          : "Режим не задан",
      ),
      el("span", `${c.batches_count} парт. · ${c.active_alerts_count} опов.`),
    );
    const more = link("Открыть камеру", `#/cameras/${c.id}`);
    more.className = "card-link";
    more.append(el("span", "→"));
    card.append(heading, readings, meta, more);
    return card;
  });
  $("#cameras").replaceChildren(
    ...(cards.length
      ? cards
      : [empty("Нет активных камер. Добавьте камеру в настройках.")]),
  );
  $("#recent-alerts").replaceChildren(...alertRows(state.alerts.slice(0, 4)));
}
function alertRows(alerts) {
  return alerts.length
    ? alerts.map((a) => {
        const row = el("article", "", "alert-row"),
          text = el("div");
        text.append(
          el(
            "strong",
            `${cameraName(a.camera_id)} · ${parameter[a.parameter]}`,
          ),
          el(
            "p",
            `${date(a.started_at)} UTC · ${names[a.status]} · ${a.ended_at ? "Режим восстановлен" : "Отклонение продолжается"}`,
          ),
        );
        row.append(
          text,
          badge(a.level),
          button("Открыть", () => openAlert(a)),
        );
        return row;
      })
    : [empty("Оповещений пока нет")];
}
async function snapshot() {
  const version = ++snapshotVersion;
  try {
    const [cameras, alerts, clock, catalog] = await Promise.all([
      api("/api/v1/cameras"),
      api("/api/v1/alerts?limit=100"),
      api("/api/v1/model-clock"),
      api("/api/v1/settings/cameras"),
    ]);
    if (version !== snapshotVersion) return;
    Object.assign(state, { cameras, alerts, clock, allCameras: catalog });
    $("#connection").textContent = "Система подключена";
    $("#connection").classList.remove("offline");
    $("#global-error").hidden = true;
    $("#model-clock").textContent = clock.model_now
      ? date(clock.model_now)
      : "Ожидаем показаний";
    $("#updated-at").textContent =
      `Обновлено в ${new Date().toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}`;
    $("#nav-alert-count").textContent = String(
      alerts.filter((a) => a.status !== "closed").length,
    );
    const options = catalog.map((c) => [
      String(c.id),
      c.name + (c.active ? "" : " · отключена"),
    ]);
    selectOptions("#batches-camera", options, "Все камеры");
    selectOptions("#alerts-camera", options, "Все камеры");
    selectOptions(
      "#register-camera",
      cameras.map((c) => [String(c.id), c.name]),
    );
    if (state.route.page === "cameras") renderCameras();
    if (state.selectedAlert && !alertBusy) {
      const updated = alerts.find((a) => a.id === state.selectedAlert.id);
      if (updated) {
        state.selectedAlert = updated;
        renderAlert();
      }
    }
    roleControls();
  } catch (error) {
    if (version !== snapshotVersion) return;
    $("#connection").textContent = "Нет связи с системой";
    $("#connection").classList.add("offline");
    $("#global-error").textContent = error.message;
    $("#global-error").hidden = false;
    $("#route-error").hidden = true;
  }
}
function route() {
  const parts = location.hash.replace(/^#\/?/, "").split("/");
  let page = parts[0] || "cameras";
  const id = /^\d+$/.test(parts[1] || "") ? Number(parts[1]) : null;
  if (page === "cameras" && id) page = "camera";
  if (page === "batches" && id) page = "batch";
  if (
    ![
      "cameras",
      "camera",
      "batches",
      "batch",
      "alerts",
      "settings",
      "demo",
    ].includes(page)
  )
    page = "cameras";
  return { page, id };
}
const titles = {
  cameras: [
    "Камеры созревания",
    "Условия хранения, состояние оборудования и партии — в одном месте.",
  ],
  camera: ["Камера", "История микроклимата, партии и команды оборудованию."],
  batches: ["Партии сыра", "Прослеживаемость от закладки до готовности."],
  batch: [
    "Карточка партии",
    "Условия созревания, показатели молока и прогноз качества.",
  ],
  alerts: ["Журнал оповещений", "Отклонения режима и действия команды."],
  settings: [
    "Настройки камер",
    "Камеры хранения и допустимые диапазоны микроклимата.",
  ],
  demo: [
    "Демонстрация",
    "Воспроизводимые сценарии для проверки учебного прототипа.",
  ],
};
async function navigate() {
  $("#route-error").hidden = true;
  $("#content").focus({ preventScroll: true });
  window.scrollTo(0, 0);
  state.route = route();
  routeVersion += 1;
  chartData = null;
  batchStaySignature = "";
  state.batch = null;
  const { page, id } = state.route;
  $$("[data-page]").forEach((n) => {
    n.hidden = n.dataset.page !== page;
  });
  const nav =
    page === "camera" ? "cameras" : page === "batch" ? "batches" : page;
  $$("[data-nav]").forEach((n) => {
    if (n.dataset.nav === nav) n.setAttribute("aria-current", "page");
    else n.removeAttribute("aria-current");
  });
  $("#page-title").textContent = titles[page][0];
  $("#page-description").textContent = titles[page][1];
  $("#breadcrumb").textContent = `Производство / ${titles[page][0]}`;
  document.title = `${titles[page][0]} · Созревание`;
  if (page === "settings") {
    state.settingsCamera = null;
    setMessage("#settings-message", "");
  }
  if (page === "batch") {
    $("#batch-facts").replaceChildren(empty("Загружаем партию…"));
    setMessage("#mass-message", "");
  }
  if (page === "camera") {
    $("#page-title").textContent = cameraName(id);
    $("#camera-facts").replaceChildren(empty("Загружаем камеру…"));
    $("#camera-batches").replaceChildren();
    $("#camera-commands").replaceChildren();
    drawCamera();
  }
  await refreshPage(true);
  roleControls();
}
async function refreshPage(force = false) {
  if (mutation) return;
  const version = routeVersion,
    requestId = ++pageRequest,
    r = { ...state.route };
  try {
    switch (r.page) {
      case "cameras":
        renderCameras();
        break;
      case "camera":
        await loadCamera(r.id, version, requestId);
        break;
      case "batches":
        await loadBatches(version, requestId);
        break;
      case "batch": {
        const data = await api(`/api/v1/batches/${r.id}`);
        if (version !== routeVersion || requestId !== pageRequest) return;
        renderBatch(data);
        break;
      }
      case "alerts":
        await loadAlerts(version, requestId);
        break;
      case "settings":
        if (force) await loadSettings(version, requestId);
        break;
      case "demo": {
        const data = await api("/demo/telemetry");
        if (version !== routeVersion || requestId !== pageRequest) return;
        state.telemetry = data;
        $("#telemetry-toggle").disabled = false;
        $("#telemetry-toggle").textContent = data.running
          ? "Остановить поток"
          : "Возобновить поток";
        $("#telemetry-state").textContent = data.running
          ? "Показания поступают автоматически"
          : "Поток остановлен. Backend продолжает обнаруживать потерю связи.";
        break;
      }
    }
    if (version === routeVersion && requestId === pageRequest)
      $("#route-error").hidden = true;
  } catch (error) {
    if (version !== routeVersion || requestId !== pageRequest) return;
    if (r.page === "demo") {
      setMessage("#demo-message", error.message);
      $("#telemetry-toggle").disabled = true;
    } else {
      $("#route-error").textContent = error.message;
      $("#route-error").hidden = !$("#global-error").hidden;
    }
  }
}
async function loadBatches(version, requestId) {
  const selected = $("#batches-camera").value;
  const cameras = selected
    ? state.allCameras.filter((c) => c.id === Number(selected))
    : state.allCameras;
  const groups = await Promise.all(
    cameras.map((c) => api(`/api/v1/cameras/${c.id}/batches`)),
  );
  if (version !== routeVersion || requestId !== pageRequest) return;
  const rows = groups
    .flat()
    .map((b) => [
      link(b.number, `#/batches/${b.id}`),
      cameraName(b.camera_id),
      `${num(b.age_days, 2)} суток`,
      date(b.started_at),
      badge(b.status),
      link("Карточка →", `#/batches/${b.id}`),
    ]);
  $("#batches-list").replaceChildren(
    table(
      ["Партия", "Камера", "Возраст", "Закладка · UTC", "Состояние", ""],
      rows,
    ),
  );
}
async function loadCamera(id, version, requestId) {
  const camera = state.cameras.find((c) => c.id === id);
  const until = state.clock.model_now,
    period = $("#camera-period").value;
  let series = { points: [], regimes: [], from: until, to: until, step: 1 };
  let seriesPromise = Promise.resolve(series);
  if (until && state.clock.history_started_at) {
    const end = Date.parse(until),
      earliest = Date.parse(state.clock.history_started_at);
    const window = { recent: 2 * 3600000, day: 86400000, week: 7 * 86400000 }[
      period
    ];
    const from = Math.max(earliest, window ? end - window : earliest),
      step = Math.min(1440, Math.max(1, Math.ceil((end - from) / 60000 / 300)));
    const params = new URLSearchParams({
      from: new Date(from).toISOString(),
      to: until,
      step,
    });
    seriesPromise = api(`/api/v1/cameras/${id}/readings?${params}`).then(
      (data) => ({
        ...data,
        from: new Date(from).toISOString(),
        to: until,
        step,
      }),
    );
  }
  const [data, commands, batches] = await Promise.all([
    seriesPromise,
    api(`/api/v1/cameras/${id}/commands`),
    api(`/api/v1/cameras/${id}/batches`),
  ]);
  if (version !== routeVersion || requestId !== pageRequest) return;
  $("#page-title").textContent = cameraName(id);
  $("#camera-facts").replaceChildren(
    metric(
      "Температура",
      camera?.temperature == null ? "—" : `${num(camera.temperature)} °C`,
      camera?.regime
        ? `Режим ${num(camera.regime.temp_min)}–${num(camera.regime.temp_max)} °C`
        : "Режим не задан",
    ),
    metric(
      "Влажность",
      camera?.humidity == null ? "—" : `${num(camera.humidity)} %`,
      camera?.regime
        ? `Режим ${num(camera.regime.rh_min)}–${num(camera.regime.rh_max)} %`
        : "Режим не задан",
    ),
    metric(
      "Состояние",
      camera ? names[camera.status] : "Отключена",
      `Последнее показание ${date(camera?.last_reading_at)} UTC`,
    ),
  );
  chartData = data;
  drawCamera();
  $("#camera-chart-status").textContent = `Шаг графика ${data.step} мин · UTC`;
  const links = el("div", "", "compact-list");
  links.append(
    ...(batches.length
      ? batches.map((b) =>
          link(
            `${b.number} · ${num(b.age_days, 2)} суток →`,
            `#/batches/${b.id}`,
          ),
        )
      : [empty("В камере пока нет партий")]),
  );
  $("#camera-batches").replaceChildren(links);
  $("#camera-commands").replaceChildren(
    ...(commands.length
      ? commands.map((c) => {
          const n = el("div", "", "command-row"),
            delivered = c.released_at
              ? c.released_delivered
              : c.issued_delivered;
          n.append(
            el(
              "strong",
              `${commandNames[c.type]} · ${c.released_at ? "Снята" : "Активна"}`,
            ),
            el(
              "small",
              `${date(c.issued_at)} UTC${c.released_at ? ` → ${date(c.released_at)} UTC` : ""} · ${delivered ? "Доставлена" : "Ожидает доставки"}`,
            ),
          );
          return n;
        })
      : [empty("Команд пока нет")]),
  );
}
function drawCamera() {
  drawChart(
    $("#camera-temperature"),
    chartData,
    "temperature",
    "temp_min",
    "temp_max",
  );
  drawChart($("#camera-humidity"), chartData, "humidity", "rh_min", "rh_max");
}
function drawBatch() {
  const series = state.batch?.history[Number($("#batch-stay").value)];
  drawChart(
    $("#batch-temperature"),
    series,
    "temperature",
    "temp_min",
    "temp_max",
  );
  drawChart($("#batch-humidity"), series, "humidity", "rh_min", "rh_max");
}
function renderBatch(data) {
  state.batch = data;
  $("#page-title").textContent = `Партия ${data.number}`;
  $("#batch-state").replaceWith(
    Object.assign(badge(data.status), { id: "batch-state" }),
  );
  $("#batch-facts").replaceChildren(
    ...[
      ["Номер", data.number],
      ["Вид сыра", data.cheese_type],
      ["Камера", cameraName(data.camera_id)],
      ["Дата закладки · UTC", date(data.started_at)],
      ["Возраст", `${num(data.age_days, 2)} суток`],
      ["Период созревания", `${data.aging_period} из 3`],
      ["Начальная масса", `${num(data.initial_mass)} кг`],
      ["Жир молока", `${num(data.milk_fat)} %`],
      ["Белок молока", `${num(data.milk_protein)} %`],
      ["Кислотность", `${num(data.milk_acidity)} °Т`],
    ].map(([key, value]) => fact(key, value)),
  );
  $("#batch-outside").textContent =
    `Зафиксировано ${num(data.time_out_of_regime_minutes)} мин вне режима. Аномальные показания исключены.`;
  const signature = JSON.stringify(
    data.history.map((h) => [h.camera_id, h.from]),
  );
  if (batchStaySignature !== signature) {
    batchStaySignature = signature;
    selectOptions(
      "#batch-stay",
      data.history.map((h, i) => [
        String(i),
        `${cameraName(h.camera_id)} · с ${date(h.from)} UTC`,
      ]),
    );
    $("#batch-stay").value = String(Math.max(0, data.history.length - 1));
  }
  $("#batch-alerts").replaceChildren(...alertRows(data.alerts));
  $("#mass-loss").textContent =
    data.mass_loss_pct == null
      ? "Контрольных замеров пока нет"
      : `Потери от массы при закладке: ${num(data.mass_loss_pct, 2)} %`;
  $("#mass-form input").max = data.initial_mass;
  const prediction = data.prediction;
  $("#ready-date").textContent = prediction
    ? day(prediction.ready_date)
    : "Ожидается расчёт";
  $("#prediction-message").textContent =
    (data.prediction_message || "Ожидаем данные для прогноза.") +
    (prediction && data.prediction_status !== "ready"
      ? " Показан последний сохранённый прогноз."
      : "");
  $("#prediction-stats").replaceChildren(
    ...(prediction
      ? [
          fact("До готовности", `${prediction.days_left} суток`),
          fact(
            "Риск брака",
            { low: "Низкий", medium: "Средний", high: "Высокий" }[
              prediction.risk_level
            ],
          ),
          fact("Расчёт на · UTC", date(prediction.computed_at)),
          fact("Применимость", {
            in_domain: "Возраст в проверенном диапазоне",
            out_of_domain: "Возраст вне обученного диапазона — экстраполяция",
            unknown: "Область применимости не подтверждена",
          }[prediction.validity || "unknown"]),
          ...["low", "medium", "high"].map((level) =>
            fact(`Вероятность: ${{low:"низкий", medium:"средний", high:"высокий"}[level]} риск`,
              `${num((prediction.probabilities?.[level] || 0) * 100, 1)} %`)),
          fact("Диапазон готовности", prediction.ready_date_interval
            ? `${day(prediction.ready_date_interval.lower)} — ${day(prediction.ready_date_interval.upper)} · номинальное покрытие ${num(prediction.ready_date_interval.confidence * 100)} % для траектории сопоставимых партий`
            : "Калиброванный диапазон недоступен"),
        ]
      : []),
  );
  $("#prediction-factors").replaceChildren(
    ...(prediction
      ? prediction.top_factors.map((f) =>
          el(
            "li",
            `${f.label || f.feature}${Number.isFinite(f.value) ? ` · ${num(f.value)} ${f.unit || ""}` : ""} · ${f.impact > 0 ? "повышает риск" : f.impact < 0 ? "снижает риск" : "без влияния"}`,
          ),
        )
      : [el("li", "Факторы появятся после расчёта прогноза.")]),
  );
  drawBatch();
  roleControls();
}
async function loadAlerts(version, requestId) {
  const params = new URLSearchParams({ limit: 100 });
  for (const [k, v] of new FormData($("#alerts-filter")))
    if (v) params.set(k, v);
  const data = await api(`/api/v1/alerts?${params}`);
  if (version !== routeVersion || requestId !== pageRequest) return;
  $("#alerts-list").replaceChildren(
    table(
      [
        "Камера и параметр",
        "Уровень",
        "Начало · UTC",
        "Статус",
        "Отклонение",
        "",
      ],
      data.map((a) => [
        `${cameraName(a.camera_id)} · ${parameter[a.parameter]}`,
        badge(a.level),
        date(a.started_at),
        badge(a.status),
        a.ended_at ? "Завершено" : "Продолжается",
        button("Открыть", () => openAlert(a), "small"),
      ]),
    ),
  );
}
function openAlert(alert) {
  state.selectedAlert = alert;
  $("#comment-form").reset();
  setMessage("#alert-message", "");
  renderAlert();
  $("#alert-dialog").showModal();
}
function renderAlert() {
  const a = state.selectedAlert;
  if (!a) return;
  $("#alert-title").textContent =
    `${cameraName(a.camera_id)} · ${parameter[a.parameter]}`;
  const description = el("div");
  description.append(
    badge(a.level),
    document.createTextNode(" "),
    badge(a.status),
  );
  description.append(
    el(
      "p",
      `Начало ${date(a.started_at)} UTC · ${a.ended_at ? `Режим восстановлен ${date(a.ended_at)} UTC` : "Отклонение продолжается"}`,
      "hint",
    ),
  );
  if (a.value != null)
    description.append(
      el(
        "p",
        `Показание: ${num(a.value)} ${a.parameter === "temperature" ? "°C" : "%"} · ${a.violated_bound?.endsWith("max") ? "выше верхней границы" : "ниже нижней границы"}`,
        "hint",
      ),
    );
  if (a.acked_at)
    description.append(
      el("p", `Принято в работу ${date(a.acked_at)} UTC`, "hint"),
    );
  if (a.closed_at)
    description.append(el("p", `Закрыто ${date(a.closed_at)} UTC`, "hint"));
  $("#alert-description").replaceChildren(description);
  $("#alert-comments").replaceChildren(
    ...(a.comments.length
      ? a.comments.map((c) => {
          const n = el("li", c.text);
          n.append(
            el(
              "small",
              c.created_at
                ? `${date(c.created_at)} UTC`
                : "Комментарий из предыдущей версии",
            ),
          );
          return n;
        })
      : [el("li", "Комментариев пока нет", "muted")]),
  );
  $("#ack-alert").disabled =
    alertBusy || a.status !== "new" || state.role === "manager";
  $("#close-alert").disabled =
    alertBusy || a.status === "closed" || state.role === "manager";
  $$("#comment-form button, #comment-form textarea").forEach((n) => {
    n.disabled = alertBusy || state.role === "manager";
  });
  $$("#alert-dialog [data-close]").forEach((n) => {
    n.disabled = alertBusy;
  });
}
async function alertAction(action, body) {
  if (alertBusy || !state.selectedAlert) return;
  alertBusy = true;
  renderAlert();
  setMessage("#alert-message", "");
  try {
    state.selectedAlert = await api(
      `/api/v1/alerts/${state.selectedAlert.id}/${action}`,
      "POST",
      body,
    );
    if (action === "comments") $("#comment-form").reset();
    await snapshot();
    await refreshPage();
  } catch (error) {
    setMessage("#alert-message", error.message);
  } finally {
    alertBusy = false;
    renderAlert();
  }
}
async function loadSettings(version, requestId) {
  const [catalog, regimes] = await Promise.all([
    api("/api/v1/settings/cameras"),
    api("/api/v1/settings/regimes"),
  ]);
  if (version !== routeVersion || requestId !== pageRequest) return;
  state.allCameras = catalog;
  $("#settings-cameras").replaceChildren(
    ...catalog.map((c) => {
      const b = button(
        c.name,
        () =>
          chooseSettings(
            c,
            regimes.find((r) => r.camera_id === c.id),
          ),
        "settings-item",
      );
      const status = badge(c.active ? "ok" : "no_data");
      status.textContent = c.active ? "Включена" : "Отключена";
      b.append(status);
      return b;
    }),
  );
  if (state.settingsCamera === null && catalog.length)
    chooseSettings(
      catalog[0],
      regimes.find((r) => r.camera_id === catalog[0].id),
    );
}
function chooseSettings(camera, regime) {
  state.settingsCamera = camera;
  setMessage("#settings-message", "");
  const form = $("#regime-form");
  form.reset();
  $("#regime-title").textContent = camera ? camera.name : "Новая камера";
  $$(".new-camera-field").forEach((n) => {
    n.hidden = Boolean(camera);
  });
  form.elements.name.required = !camera;
  $("#camera-toggle").hidden = !camera;
  $("#camera-toggle").textContent = camera?.active ? "Отключить" : "Включить";
  for (const [k, v] of Object.entries(
    regime || { temp_min: 14, temp_max: 16, rh_min: 88, rh_max: 92 },
  ))
    if (form.elements.namedItem(k)) form.elements.namedItem(k).value = v;
  roleControls();
}
async function submitForm(form, messageSelector, work) {
  if (mutation) return;
  mutation = true;
  const buttons = [...form.querySelectorAll("button")];
  buttons.forEach((b) => {
    b.disabled = true;
  });
  setMessage(messageSelector, "");
  try {
    await work();
  } catch (error) {
    setMessage(messageSelector, error.message);
  } finally {
    mutation = false;
    buttons.forEach((b) => {
      b.disabled = false;
    });
    if (state.route.page === "settings") {
      const message = $(messageSelector).textContent;
      await refreshPage(true);
      $(messageSelector).textContent = message;
    }
    roleControls();
  }
}
$("#regime-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (state.role !== "technologist") return;
  void submitForm(event.currentTarget, "#settings-message", async () => {
    const form = $("#regime-form"),
      values = Object.fromEntries(new FormData(form));
    for (const key of ["temp_min", "temp_max", "rh_min", "rh_max"])
      values[key] = Number(values[key]);
    if (values.temp_min >= values.temp_max || values.rh_min >= values.rh_max)
      throw new Error("Нижняя граница должна быть меньше верхней.");
    const camera = state.settingsCamera;
    if (camera) {
      delete values.name;
      delete values.period_no;
      await api(`/api/v1/settings/regimes/${camera.id}`, "PUT", values);
    } else {
      values.period_no = Number(values.period_no);
      await api("/api/v1/settings/cameras", "POST", values);
      state.settingsCamera = null;
    }
    setMessage(
      "#settings-message",
      "Режим сохранён. Новые границы применятся к следующим показаниям.",
      true,
    );
    await snapshot();
  });
});
$("#new-camera").addEventListener("click", () => chooseSettings(null, null));
$("#camera-toggle").addEventListener("click", async () => {
  if (mutation || !state.settingsCamera || state.role !== "technologist")
    return;
  const camera = state.settingsCamera;
  mutation = true;
  roleControls();
  try {
    await api(`/api/v1/settings/cameras/${camera.id}/active`, "PUT", {
      active: !camera.active,
    });
    state.settingsCamera = null;
    await snapshot();
  } catch (error) {
    setMessage("#settings-message", error.message);
  } finally {
    mutation = false;
    await refreshPage(true);
    roleControls();
  }
});
function openRegistration() {
  if (state.role !== "technologist") return;
  const form = $("#register-form");
  form.reset();
  if (state.route.page === "camera")
    $("#register-camera").value = String(state.route.id);
  const now = state.clock.model_now;
  if (now) {
    form.elements.started_at.value = now.slice(0, 16);
    form.elements.started_at.max = now.slice(0, 16);
  } else form.elements.started_at.removeAttribute("max");
  setMessage("#register-message", "");
  $("#register-dialog").showModal();
}
$$('[data-action="register"]').forEach((b) =>
  b.addEventListener("click", openRegistration),
);
$("#register-form").addEventListener("submit", (event) => {
  event.preventDefault();
  void submitForm(event.currentTarget, "#register-message", async () => {
    const values = Object.fromEntries(new FormData($("#register-form")));
    for (const k of [
      "camera_id",
      "initial_mass",
      "milk_fat",
      "milk_protein",
      "milk_acidity",
    ])
      values[k] = Number(values[k]);
    values.started_at = new Date(`${values.started_at}Z`).toISOString();
    const saved = await api("/api/v1/batches", "POST", values);
    $("#register-dialog").close();
    await snapshot();
    location.hash = `#/batches/${saved.id}`;
  });
});
$("#mass-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!state.batch) return;
  void submitForm(event.currentTarget, "#mass-message", async () => {
    const data = await api(
      `/api/v1/batches/${state.batch.id}/mass-checks`,
      "POST",
      { mass: Number($("#mass-form input").value) },
    );
    renderBatch(data);
    $("#mass-form").reset();
    setMessage("#mass-message", "Замер сохранён.", true);
  });
});
$$("[data-close]").forEach((b) =>
  b.addEventListener("click", () => {
    if (!mutation && !alertBusy) $(`#${b.dataset.close}`).close();
  }),
);
$$("dialog").forEach((d) =>
  d.addEventListener("cancel", (event) => {
    if (mutation || alertBusy) event.preventDefault();
  }),
);
$("#alert-dialog").addEventListener("close", () => {
  state.selectedAlert = null;
});
$("#ack-alert").addEventListener("click", () => {
  void alertAction("ack");
});
$("#close-alert").addEventListener("click", () => {
  void alertAction("close");
});
$("#comment-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = event.currentTarget.elements.text.value.trim();
  if (text) void alertAction("comments", { text });
});
$("#role").addEventListener("change", (event) => {
  state.role = event.target.value;
  roleControls();
});
$("#batches-camera").addEventListener("change", () => {
  void refreshPage();
});
$("#camera-period").addEventListener("change", () => {
  void refreshPage();
});
$("#batch-stay").addEventListener("change", drawBatch);
$("#alerts-filter").addEventListener("submit", (event) => {
  event.preventDefault();
  void refreshPage();
});
$("#alerts-filter").addEventListener("reset", () => {
  queueMicrotask(() => {
    void refreshPage();
  });
});
const scenarios = [
  [
    "normal",
    "Нормальный режим",
    "Восстановить передачу корректных показаний от камер.",
  ],
  [
    "cooling_failure",
    "Перегрев камеры 2",
    "Отказ охлаждения на 6 модельных минут. Проверка предупреждения.",
  ],
  [
    "restore_cooling",
    "Восстановить охлаждение",
    "Снять отказ и проследить возврат температуры в допустимый диапазон.",
  ],
  [
    "long_cooling_failure",
    "Длительный перегрев",
    "Отклонение на 61 модельную минуту. Проверка критического уровня.",
  ],
  [
    "humidifier_failure",
    "Падение влажности",
    "Отказ увлажнителя в камере 3 на 6 модельных минут.",
  ],
  [
    "connection_loss",
    "Обрыв связи камеры 1",
    "Камера перестаёт отправлять данные, соседние продолжают работать.",
  ],
  [
    "bad_reading",
    "Сбой датчика",
    "Показание 85 °C в камере 2. Проверка исключения аномалии.",
  ],
];
$("#scenarios").replaceChildren(
  ...scenarios.map(([key, name, description]) => {
    const card = el("article", "", "scenario-card");
    card.append(
      el("h2", name),
      el("p", description),
      button("Запустить сценарий →", () => runScenario(key)),
    );
    return card;
  }),
);
async function runScenario(key) {
  if (mutation) return;
  mutation = true;
  $$("#scenarios button, #telemetry-toggle").forEach((b) => {
    b.disabled = true;
  });
  setMessage("#demo-message", "Выполняем сценарий…", true);
  try {
    const data = await api(`/demo/scenarios/${key}`, "POST");
    setMessage(
      "#demo-message",
      `Сценарий выполнен · ${date(data.model_now)} UTC · принято ${data.accepted}, аномалий ${data.anomalies}`,
      true,
    );
    await snapshot();
  } catch (error) {
    setMessage("#demo-message", error.message);
  } finally {
    mutation = false;
    $$("#scenarios button").forEach((b) => {
      b.disabled = false;
    });
    await refreshPage();
  }
}
$("#telemetry-toggle").addEventListener("click", async () => {
  if (mutation || !state.telemetry) return;
  mutation = true;
  $("#telemetry-toggle").disabled = true;
  try {
    await api("/demo/telemetry", "PUT", { running: !state.telemetry.running });
    setMessage("#demo-message", "Состояние потока изменено.", true);
  } catch (error) {
    setMessage("#demo-message", error.message);
  } finally {
    mutation = false;
    await refreshPage();
  }
});
new ResizeObserver(drawCamera).observe($("#camera-temperature"));
new ResizeObserver(drawBatch).observe($("#batch-temperature"));
let stream;
function connectStream() {
  stream?.close();
  stream = new EventSource("/api/v1/stream");
  stream.addEventListener("open", () => {
    $("#stream-status").textContent = "Обновляется автоматически";
  });
  for (const name of ["snapshot", "reading", "camera_status", "alert"])
    stream.addEventListener(name, () => scheduleRefresh());
  stream.addEventListener("error", () => {
    $("#stream-status").textContent = "Восстанавливаем соединение";
    if (stream.readyState === EventSource.CLOSED)
      setTimeout(connectStream, 3000);
  });
}
let refreshTimer;
function scheduleRefresh() {
  if (refreshTimer) return;
  refreshTimer = setTimeout(async () => {
    refreshTimer = null;
    if (!mutation) {
      await snapshot();
      await refreshPage();
    }
  }, 350);
}
async function poll() {
  if (!mutation) {
    await snapshot();
    await refreshPage();
  }
  setTimeout(poll, 5000);
}
window.addEventListener("hashchange", () => {
  void navigate();
});
window.addEventListener("pagehide", () => {
  stream?.close();
});
await snapshot();
await navigate();
connectStream();
setTimeout(poll, 5000);

// Keep the skip link on the current screen instead of treating its hash as a route.
$(".skip-link").addEventListener("click", (event) => {
  event.preventDefault();
  $("#content").focus();
});
