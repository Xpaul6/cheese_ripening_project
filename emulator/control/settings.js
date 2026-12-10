const role = document.querySelector("#demo-role");
const settings = document.querySelector("#settings");
const picker = document.querySelector("#settings-camera");
const form = document.querySelector("#regime-form");
const notice = document.querySelector("#settings-status");
const addButton = document.querySelector("#add-camera");
const toggleButton = document.querySelector("#toggle-camera");
const extra = form.querySelectorAll(".camera-new");
const fields = ["temp_min", "temp_max", "rh_min", "rh_max"];
let catalogue = { cameras: [], regimes: [] };
let adding = false;
let pending = false;
const saveButton = form.querySelector('button[type="submit"]');

async function request(path, method = "GET", payload) {
  const response = await fetch(path, {
    method,
    headers: payload ? { "Content-Type": "application/json" } : undefined,
    body: payload ? JSON.stringify(payload) : undefined,
  });
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Проверьте границы режима");
  return result;
}

function render() {
  const camera = catalogue.cameras.find(item => item.id === Number(picker.value));
  const regime = catalogue.regimes.find(item => item.camera_id === camera?.id);
  extra.forEach(item => { item.hidden = !adding; });
  form.elements.name.required = adding;
  form.hidden = !adding && !camera;
  for (const field of fields) form.elements[field].value = regime?.[field] ?? "";
  toggleButton.disabled = pending || adding || !camera;
  toggleButton.textContent = camera?.active ? "Отключить камеру" : "Включить камеру";
}

async function load(preferred = picker.value) {
  try {
    catalogue = await request("/demo/settings");
    picker.replaceChildren(...catalogue.cameras.map(camera => {
      const option = document.createElement("option");
      option.value = camera.id;
      option.textContent = camera.active ? camera.name : `${camera.name} · отключена`;
      return option;
    }));
    if (catalogue.cameras.some(camera => String(camera.id) === String(preferred))) picker.value = preferred;
    render();
  } catch (error) {
    notice.textContent = error.message;
  }
}

role.addEventListener("change", () => {
  settings.hidden = role.value !== "technologist";
  document.querySelector("#register-batch").hidden = settings.hidden;
});
document.querySelector("#register-batch").hidden = role.value !== "technologist";
settings.addEventListener("toggle", () => { if (settings.open) void load(); });
picker.addEventListener("change", () => { adding = false; render(); });
addButton.addEventListener("click", () => {
  adding = true;
  form.elements.name.value = "";
  render();
  form.elements.name.focus();
});
toggleButton.addEventListener("click", async () => {
  if (pending) return;
  const camera = catalogue.cameras.find(item => item.id === Number(picker.value));
  toggleButton.disabled = true;
  pending = true;
  try {
    await request(`/demo/settings/${camera.id}/active`, "PUT", { active: !camera.active });
    await load(camera.id);
  } catch (error) {
    notice.textContent = error.message;
  } finally {
    pending = false;
    render();
  }
});
form.addEventListener("submit", async event => {
  event.preventDefault();
  if (pending) return;
  pending = true;
  saveButton.disabled = true;
  const data = Object.fromEntries(fields.map(field => [field, Number(form.elements[field].value)]));
  try {
    if (adding) {
      data.name = form.elements.name.value;
      data.period_no = Number(form.elements.period_no.value);
      const camera = await request("/demo/settings/cameras", "POST", data);
      adding = false;
      await load(camera.id);
    } else {
      await request(`/demo/settings/${picker.value}/regime`, "PUT", data);
      await load();
    }
    notice.textContent = "Настройки сохранены";
  } catch (error) {
    notice.textContent = error.message;
  } finally {
    pending = false;
    saveButton.disabled = false;
    toggleButton.disabled = adding || !picker.value;
  }
});
