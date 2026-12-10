"use strict";

const $ = (id) => document.getElementById(id);
const riskLabels = { low: "Низкий", medium: "Средний", high: "Высокий" };
const riskCaptions = {
  low: "Модель относит партию к группе низкого риска.",
  medium: "Модель относит партию к группе среднего риска.",
  high: "Модель относит партию к группе высокого риска.",
};
const dateFormat = new Intl.DateTimeFormat("ru-RU", {
  day: "numeric", month: "long", year: "numeric", timeZone: "UTC",
});
const numberFormat = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });
let batches = [];
let activeRequest = null;
let requestNumber = 0;
let loadingList = false;

function formatDate(value) {
  return dateFormat.format(new Date(value.length === 10 ? `${value}T00:00:00Z` : value));
}

function dayWord(value) {
  const mod100 = value % 100;
  if (mod100 >= 11 && mod100 <= 14) return "дней";
  if (value % 10 === 1) return "день";
  if (value % 10 >= 2 && value % 10 <= 4) return "дня";
  return "дней";
}

function showError(message) {
  $("error-text").textContent = message;
  $("error").hidden = false;
}

async function fetchJSON(url, options = {}) {
  const response = await fetch(url, { cache: "no-store", ...options });
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const messages = {
      404: "Для этой партии не найдена история наблюдений.",
      409: "История партии неполная или отстаёт от модельной даты. Обновите данные и повторите запрос.",
      503: "ML-сервис или данные пока недоступны. Проверьте запуск модели и CSV с партиями.",
    };
    const detail = typeof body?.detail === "string" ? body.detail : null;
    throw new Error(detail || messages[response.status] || "Не удалось получить прогноз. Повторите запрос.");
  }
  if (!body) throw new Error("Сервис вернул пустой ответ. Повторите запрос.");
  return body;
}

function renderProbabilities(probabilities) {
  $("probabilities").replaceChildren();
  for (const level of ["low", "medium", "high"]) {
    const value = Math.max(0, Math.min(1, probabilities[level]));
    const row = document.createElement("div");
    row.className = `probability-row ${level}`;
    const label = document.createElement("span");
    label.textContent = riskLabels[level];
    const track = document.createElement("div");
    track.className = "probability-track";
    track.setAttribute("aria-hidden", "true");
    const fill = document.createElement("span");
    fill.style.width = `${value * 100}%`;
    track.append(fill);
    const percent = document.createElement("strong");
    percent.textContent = `${numberFormat.format(value * 100)} %`;
    row.append(label, track, percent);
    $("probabilities").append(row);
  }
}

function renderFactors(factors) {
  $("factors").replaceChildren();
  const maxImpact = Math.max(...factors.map((factor) => Math.abs(factor.impact)), 0.00001);
  for (const factor of factors) {
    const direction = factor.impact > 0 ? "increases_risk" : factor.impact < 0 ? "decreases_risk" : "neutral";
    const item = document.createElement("li");
    item.className = `factor ${direction}`;
    const heading = document.createElement("div");
    heading.className = "factor-heading";
    const description = document.createElement("div");
    const label = document.createElement("h3");
    label.className = "factor-name";
    label.textContent = factor.label || factor.feature;
    description.append(label);
    if (Number.isFinite(factor.value)) {
      const value = document.createElement("p");
      value.className = "factor-value";
      value.textContent = `У этой партии: ${numberFormat.format(factor.value)} ${factor.unit || ""}`.trim();
      description.append(value);
    }
    const badge = document.createElement("span");
    badge.className = "factor-direction";
    badge.textContent = direction === "increases_risk" ? "Повышает риск" : direction === "decreases_risk" ? "Снижает риск" : "Без влияния";
    heading.append(description, badge);
    const track = document.createElement("div");
    track.className = "factor-track";
    track.setAttribute("aria-hidden", "true");
    const negative = document.createElement("div");
    negative.className = "factor-half negative";
    const positive = document.createElement("div");
    positive.className = "factor-half positive";
    const bar = document.createElement("span");
    bar.className = "factor-bar";
    bar.style.width = `${Math.abs(factor.impact) / maxImpact * 100}%`;
    (factor.impact < 0 ? negative : positive).append(bar);
    track.append(negative, positive);
    item.append(heading, track);
    $("factors").append(item);
  }
}

function renderPrediction(prediction, batch) {
  $("prediction-title").textContent = `Партия №${batch.batch_id}`;
  $("computed-date").textContent = `Расчёт на ${formatDate(prediction.computed_at)}`;
  $("model-date").textContent = formatDate(prediction.computed_at);
  $("ready-date").textContent = formatDate(prediction.ready_date);
  $("days-left").textContent = prediction.days_left === 0 ? "Прогнозируемая дата готовности наступила" : `Ещё ${prediction.days_left} ${dayWord(prediction.days_left)} до готовности`;
  $("risk-level").textContent = `${riskLabels[prediction.risk_level]} риск`;
  $("risk-level").className = `risk-level ${prediction.risk_level}`;
  $("risk-caption").textContent = riskCaptions[prediction.risk_level];
  const total = batch.age_days + prediction.days_left;
  $("maturity-fill").style.width = `${Math.min(100, batch.age_days / Math.max(1, total) * 100)}%`;
  $("age-label").textContent = `Возраст: ${batch.age_days} ${dayWord(batch.age_days)}`;
  $("total-label").textContent = `Срок: ≈ ${total} ${dayWord(total)}`;
  renderProbabilities(prediction.probabilities);
  renderFactors(prediction.top_factors);
  renderComparison(prediction);
  $("prediction").hidden = false;
}

function renderComparison(prediction) {
  $("comparison-predicted").textContent = formatDate(prediction.ready_date);
  $("actual-ready-date").textContent = "—";
  $("prediction-error").textContent = "—";
  $("prediction-error").className = "comparison-error";
  if (prediction.comparison_status !== "available") {
    const messages = {
      not_configured: "Итоговые данные синтетики не подключены. Сравнение пока недоступно.",
      missing_outcome: "Для этой партии пока нет подтверждённого результата в синтетике.",
      unavailable: "Не удалось прочитать или сопоставить итоговые данные. Прогноз показан без сравнения.",
    };
    $("error-direction").textContent = messages[prediction.comparison_status] || "Сравнение пока недоступно.";
    return;
  }
  $("actual-ready-date").textContent = formatDate(prediction.actual_ready_date);
  const absolute = prediction.absolute_error_days;
  $("prediction-error").textContent = `${absolute} ${dayWord(absolute)}`;
  $("prediction-error").classList.toggle("exact", prediction.error_days === 0);
  $("error-direction").textContent = prediction.error_days === 0
    ? "Прогноз совпал с фактической датой готовности."
    : `Модель предсказала готовность на ${absolute} ${dayWord(absolute)} ${prediction.error_days < 0 ? "раньше" : "позже"} фактического результата.`;
}

async function loadPrediction() {
  const batch = batches.find((item) => item.batch_id === Number($("batch-select").value));
  if (!batch) return;
  activeRequest?.abort();
  activeRequest = new AbortController();
  const currentRequest = ++requestNumber;
  $("error").hidden = true;
  $("prediction").hidden = true;
  $("empty-state").hidden = true;
  $("status").textContent = `Рассчитываем прогноз для партии №${batch.batch_id}…`;
  $("results").setAttribute("aria-busy", "true");
  $("refresh").disabled = true;
  $("started-at").textContent = formatDate(batch.started_at);
  $("batch-age").textContent = `${batch.age_days} ${dayWord(batch.age_days)}`;
  $("batch-period").textContent = `${batch.period_no} из 3`;
  const address = new URL(window.location.href);
  address.searchParams.set("batch", String(batch.batch_id));
  window.history.replaceState(null, "", address);
  try {
    const body = await fetchJSON("/demo/predict", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ batch_ids: [batch.batch_id] }), signal: activeRequest.signal,
    });
    if (currentRequest !== requestNumber) return;
    const prediction = body.predictions?.find((item) => item.batch_id === batch.batch_id);
    if (!prediction) throw new Error("Сервис не вернул прогноз для выбранной партии.");
    renderPrediction(prediction, batch);
    $("status").textContent = `Прогноз для партии №${batch.batch_id} готов.`;
  } catch (error) {
    if (error.name === "AbortError" || currentRequest !== requestNumber) return;
    $("status").textContent = "Прогноз не получен.";
    showError(error instanceof TypeError ? "Не удаётся связаться с ML-сервисом. Проверьте, что он запущен." : error.message);
  } finally {
    if (currentRequest === requestNumber) {
      $("results").setAttribute("aria-busy", "false");
      $("refresh").disabled = false;
    }
  }
}

async function loadBatches() {
  if (loadingList) return;
  loadingList = true;
  $("error").hidden = true;
  $("retry").disabled = true;
  $("batch-select").disabled = true;
  $("status").textContent = "Загружаем список партий…";
  $("results").setAttribute("aria-busy", "true");
  try {
    const body = await fetchJSON("/demo/batches");
    batches = body.batches;
    $("model-date").textContent = formatDate(body.model_now);
    $("batch-count").textContent = `(${batches.length})`;
    $("batch-select").replaceChildren();
    if (!batches.length) {
      $("status").textContent = "";
      $("empty-state").hidden = false;
      $("batch-select").append(new Option("Нет доступных партий", ""));
      return;
    }
    for (const batch of batches) {
      $("batch-select").append(new Option(`Партия №${batch.batch_id}`, String(batch.batch_id)));
    }
    const fromURL = Number(new URLSearchParams(window.location.search).get("batch"));
    if (batches.some((batch) => batch.batch_id === fromURL)) $("batch-select").value = String(fromURL);
    $("batch-select").disabled = false;
    await loadPrediction();
  } catch (error) {
    $("status").textContent = "Не удалось загрузить партии.";
    showError(error instanceof TypeError ? "Не удаётся связаться с ML-сервисом. Проверьте, что он запущен." : error.message);
  } finally {
    loadingList = false;
    $("retry").disabled = false;
    $("results").setAttribute("aria-busy", "false");
  }
}

$("batch-select").addEventListener("change", loadPrediction);
$("refresh").addEventListener("click", loadPrediction);
$("retry").addEventListener("click", () => batches.length ? loadPrediction() : loadBatches());
loadBatches();
