// Corkboard's client for a pin's page.
//
//   import { host } from "/_host/client.js";
//   host.onState((state) => { ...draw the page from state... });
//
// The page draws; this module talks to the host. It never uses innerHTML:
// everything shown is set as text, so nothing a visitor typed can become markup.

const pin = location.pathname.split("/")[1];
const api = `/${pin}/api`;
const listeners = new Set();
const forms = new Map();
const POLL_MS = 30000;

let current = null;
let delivered = null; // the state last handed to the listeners, as text
let latest = 0;
let timer = null;

function node(tag, text, attributes) {
  const made = document.createElement(tag);
  if (text !== undefined && text !== null) made.textContent = text;
  for (const [name, value] of Object.entries(attributes || {})) {
    if (value !== false && value !== null && value !== undefined) made.setAttribute(name, value === true ? "" : value);
  }
  return made;
}

async function call(method, path, body) {
  const options = { method, credentials: "same-origin", headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let reply;
  try {
    reply = await fetch(api + path, options);
  } catch (problem) {
    throw Object.assign(new Error("The page could not reach the host."), { status: 0 });
  }
  let data = null;
  try {
    data = await reply.json();
  } catch (problem) {
    data = null;
  }
  if (reply.status === 401 && data && data.needs === "code") {
    location.reload(); // the code is no longer accepted: the host will ask for it
  }
  if (!reply.ok) {
    const message = (data && data.error) || "Something went wrong.";
    throw Object.assign(new Error(message), { status: reply.status, needs: data && data.needs });
  }
  return data;
}

// Hand the state to the page. A page redraws by putting its forms back in
// place, and a field that is moved loses the cursor, so the field in use is
// given it back afterwards, unless the page put the cursor somewhere itself.
function deliver(state) {
  const active = document.activeElement;
  let span = [];
  try {
    span = [active.selectionStart, active.selectionEnd];
  } catch (problem) { /* some kinds of field refuse to say */ }
  for (const listener of listeners) {
    try {
      listener(state);
    } catch (problem) {
      console.error(problem);
    }
  }
  const lost = !document.activeElement || document.activeElement === document.body;
  if (active && active !== document.body && lost && active.isConnected) {
    active.focus({ preventScroll: true });
    if (typeof span[0] === "number") {
      try {
        active.setSelectionRange(span[0], span[1]);
      } catch (problem) { /* not a field that keeps a place */ }
    }
  }
}

// Ask the host for the state. The listeners hear of it only if it differs
// from what they were last given, so a page is not redrawn for nothing.
async function refresh() {
  const mine = ++latest;
  const state = await call("GET", "/state");
  if (mine !== latest) return current; // a newer request is already on its way
  const text = JSON.stringify(state);
  current = state;
  if (text !== delivered) {
    delivered = text;
    deliver(state);
  }
  return state;
}

function schedule() {
  clearInterval(timer);
  if (!document.hidden && listeners.size) {
    timer = setInterval(() => refresh().catch(() => {}), POLL_MS);
  }
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && listeners.size) refresh().catch(() => {});
  schedule();
});

function control(name, spec, id) {
  if (spec.type === "bool") return node("input", null, { type: "checkbox", id, name });
  if (spec.type === "choice") {
    const select = node("select", null, { id, name, required: spec.required });
    if (!spec.required) select.append(node("option", "", { value: "" }));
    for (const value of spec.values) select.append(node("option", value, { value }));
    return select;
  }
  if (spec.type === "text" && spec.multiline) {
    return node("textarea", null, { id, name, maxlength: spec.max, required: spec.required, rows: 4 });
  }
  const types = { text: "text", int: "number", date: "date", time: "time" };
  return node("input", null, {
    type: types[spec.type], id, name, required: spec.required,
    maxlength: spec.type === "text" ? spec.max : null,
    min: spec.type === "int" ? spec.min : null,
    max: spec.type === "int" ? spec.max : null,
    step: spec.type === "int" ? 1 : null,
  });
}

function fill(input, spec, value) {
  if (spec.type === "bool") input.checked = value === true;
  else input.value = value === null || value === undefined ? "" : String(value);
}

function read(input, spec) {
  if (spec.type === "bool") return input.checked;
  if (input.value === "") return null;
  if (spec.type === "int") return Number(input.value);
  return input.value;
}

// A form for one collection, built from the pin's manifest. Asking again for
// the same form returns the same element, so a redraw of the page does not
// wipe what somebody is half-way through typing.
//
// `defaults` are starting values for a new entry. `fixed` are values the page
// decides: each is set on every call, sent with the rest, and its field is left
// out of the form.
function form(collection, options) {
  const { record = null, parent = null, submitLabel = null, defaults = null, fixed = null } = options || {};
  const key = `${collection}|${record ? record.id : "new"}|${parent || ""}`;
  const fields = current.app.collections[collection].fields;
  let entry = forms.get(key);
  if (!entry) {
    const element = node("form", null, { class: "cb-form", novalidate: false });
    const inputs = {};
    const rows = {};
    for (const [name, spec] of Object.entries(fields)) {
      const id = `cb-${key.replace(/[^a-z0-9]/gi, "-")}-${name}`;
      const input = control(name, spec, id);
      const label = node("label", spec.label, { for: id });
      const row = node("p", null, { class: `cb-field cb-${spec.type}` });
      if (spec.type === "bool") row.append(input, label);
      else row.append(label, input);
      input.addEventListener("input", () => { entry.dirty = true; });
      element.append(row);
      inputs[name] = input;
      rows[name] = row;
    }
    const problem = node("p", "", { class: "cb-problem", role: "alert" });
    const submit = node("button", "", { type: "submit" });
    element.append(problem, submit);
    entry = { element, inputs, rows, problem, submit, dirty: false, shown: undefined, held: "" };
    forms.set(key, entry);
    element.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!element.reportValidity()) return;
      const data = {};
      for (const [name, spec] of Object.entries(fields)) data[name] = read(inputs[name], spec);
      submit.disabled = true;
      problem.textContent = "";
      try {
        if (entry.record) await call("PATCH", `/${collection}/${entry.record.id}`, { data });
        else await call("POST", `/${collection}`, { data, parent });
        entry.dirty = false;
        if (!entry.record) forms.delete(key); // a new entry now has an id of its own
        await refresh();
      } catch (failure) {
        problem.textContent = failure.message;
      } finally {
        submit.disabled = false;
      }
    });
  }
  entry.record = record;
  entry.submit.textContent = submitLabel || (record ? "Save" : "Add");
  const stamp = record ? record.updated : "new";
  if (!entry.dirty && entry.shown !== stamp) {
    const start = record ? record.data : (defaults || {});
    for (const [name, spec] of Object.entries(fields)) fill(entry.inputs[name], spec, Object.hasOwn(start, name) ? start[name] : null);
    entry.shown = stamp;
  }
  const held = Object.keys(fields).filter((name) => fixed && Object.hasOwn(fixed, name));
  for (const name of held) fill(entry.inputs[name], fields[name], fixed[name]);
  if (entry.held !== held.join("|")) { // only when the set changes: moving a field takes the cursor out of it
    entry.held = held.join("|");
    const shown = Object.keys(fields).filter((name) => !held.includes(name)).map((name) => entry.rows[name]);
    entry.element.replaceChildren(...shown, entry.problem, entry.submit);
  }
  return entry.element;
}

// A button that removes an entry. It asks once more before it does.
function removeButton(collection, record, label) {
  const button = node("button", label || "Remove", { type: "button", class: "cb-remove" });
  let armed = false;
  button.addEventListener("click", async () => {
    if (!armed) {
      armed = true;
      button.textContent = "Really remove?";
      setTimeout(() => { armed = false; button.textContent = label || "Remove"; }, 4000);
      return;
    }
    button.disabled = true;
    try {
      await call("DELETE", `/${collection}/${record.id}`);
      forms.delete(`${collection}|${record.id}|`);
      await refresh();
    } catch (failure) {
      button.disabled = false;
      button.textContent = failure.message;
    }
  });
  return button;
}

// Where signing in should come back to: the address in view, with its "#"
// part, when the host will take it (short, plain characters), and otherwise
// the pin itself.
function here() {
  const full = location.pathname + location.search + location.hash;
  return full.length <= 200 && /^[\x21-\x5b\x5d-\x7e]+$/.test(full) ? full : location.pathname;
}

// What to show somebody who is not signed in.
function signInPrompt(text) {
  const box = node("p", null, { class: "cb-signin" });
  const providers = (current && current.providers) || [];
  if (!providers.length) {
    box.textContent = "Signing in is not set up on this host.";
    return box;
  }
  box.append(node("span", text || "Sign in to take part: "));
  for (const provider of providers) {
    const href = `/_host/login/${provider.name}?next=${encodeURIComponent(here())}`;
    box.append(node("a", provider.label, { href, class: "cb-provider" }), " ");
  }
  return box;
}

function signOutButton(label) {
  const button = node("button", label || "Sign out", { type: "button", class: "cb-signout" });
  button.addEventListener("click", async () => {
    button.disabled = true;
    await fetch("/_host/logout", { method: "POST", credentials: "same-origin" }).catch(() => {});
    location.reload();
  });
  return button;
}

export const host = {
  pin,
  get state() { return current; },
  // Call fn with the pin's state now and after every change. Returns a
  // function that stops the calls.
  onState(fn) {
    listeners.add(fn);
    if (current) fn(current);
    refresh().catch((failure) => console.error(failure));
    schedule();
    return () => { listeners.delete(fn); schedule(); };
  },
  refresh,
  create: (collection, data, parent) => call("POST", `/${collection}`, { data, parent: parent || null }).then((made) => refresh().then(() => made)),
  edit: (collection, id, data) => call("PATCH", `/${collection}/${id}`, { data }).then((changed) => refresh().then(() => changed)),
  remove: (collection, id) => call("DELETE", `/${collection}/${id}`).then(() => refresh()),
  form,
  removeButton,
  signInPrompt,
  signOutButton,
  node,
};
