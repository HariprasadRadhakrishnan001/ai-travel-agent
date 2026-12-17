const form = document.getElementById("search");
const input = document.getElementById("query");
const submit = document.getElementById("submit");
const suggestions = document.getElementById("suggestions");
const recentList = document.getElementById("recent");
const loading = document.getElementById("loading");

let recent = [];
let suggestionsOffered = false;
let pendingId = null;
let ready = false;
let parentOrigin = "*";

function send(type, fields = {}) {
  window.parent.postMessage({ isStreamlitMessage: true, type, ...fields }, parentOrigin);
}

function resize() {
  send("streamlit:setFrameHeight", { height: Math.ceil(form.getBoundingClientRect().height) });
}

function showRecent() {
  if (suggestionsOffered || input.value || pendingId || !recent.length) return;
  suggestionsOffered = true;
  recentList.replaceChildren(...recent.map(question => {
    const choice = document.createElement("button");
    choice.type = "button";
    choice.textContent = question;
    choice.addEventListener("click", () => {
      input.value = question;
      input.setCustomValidity("");
      suggestions.hidden = true;
      input.focus();
    });
    return choice;
  }));
  suggestions.hidden = false;
}

input.addEventListener("focus", showRecent);
input.addEventListener("click", showRecent);
input.addEventListener("input", () => {
  input.setCustomValidity("");
  suggestions.hidden = true;
});
form.addEventListener("focusout", event => {
  if (event.relatedTarget && !form.contains(event.relatedTarget)) suggestions.hidden = true;
});
form.addEventListener("keydown", event => {
  if (event.key === "Escape" && !suggestions.hidden) {
    suggestions.hidden = true;
    input.focus();
  }
});
input.addEventListener("keydown", event => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !event.isComposing) {
    event.preventDefault();
    form.requestSubmit();
  }
});
form.addEventListener("submit", event => {
  event.preventDefault();
  if (!ready || pendingId) return;
  const question = input.value.trim();
  if (!question) {
    input.setCustomValidity("Please enter a travel query.");
    input.reportValidity();
    return;
  }
  pendingId = crypto.randomUUID();
  submit.disabled = true;
  input.readOnly = true;
  suggestions.hidden = true;
  loading.hidden = false;
  form.setAttribute("aria-busy", "true");
  send("streamlit:setComponentValue", { dataType: "json", value: { id: pendingId, question } });
});

window.addEventListener("message", event => {
  if (event.source !== window.parent || event.data?.type !== "streamlit:render") return;
  parentOrigin = event.origin;
  ready = true;
  const args = event.data.args || {};
  recent = args.recent || [];
  if (pendingId && args.completed_id === pendingId) {
    pendingId = null;
    suggestionsOffered = false;
    input.value = "";
    input.readOnly = false;
    submit.disabled = false;
    loading.hidden = true;
    form.removeAttribute("aria-busy");
    input.blur();
  }
  if (document.activeElement === input) showRecent();
  resize();
});
new ResizeObserver(resize).observe(form);
send("streamlit:componentReady", { apiVersion: 1 });
resize();
