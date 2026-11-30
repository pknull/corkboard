// Behaviour of corkboard/assets/client.js, run by tests/test_client.py:
//
//   node tests/client_behaviour.mjs
//
// The module is loaded against a small stand-in for the browser: enough of a
// document for it to build its forms and links, and a fetch that plays the host.
// It prints one line per failed check and exits 1 if there were any.

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const failures = [];
function check(what, condition, detail) {
  if (!condition) failures.push(detail === undefined ? what : `${what}: ${JSON.stringify(detail)}`);
}

class Element {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.attributes = {};
    this.listeners = {};
    this.parent = null;
    this.textContent = "";
    this.value = "";
    this.checked = false;
  }
  setAttribute(name, value) { this.attributes[name] = String(value); if (name === "name") this.name = String(value); }
  getAttribute(name) { return name in this.attributes ? this.attributes[name] : null; }
  contains(other) { for (let at = other; at; at = at.parent) if (at === this) return true; return false; }
  remove() {
    if (!this.parent) return;
    // As in a browser: a field taken out of the page loses the cursor.
    if (this.contains(document.activeElement)) document.activeElement = document.body;
    this.parent.children = this.parent.children.filter((child) => child !== this);
    this.parent = null;
  }
  append(...items) {
    for (const item of items) {
      if (item instanceof Element) { item.remove(); item.parent = this; }
      this.children.push(item);
    }
  }
  replaceChildren(...items) {
    for (const child of [...this.children]) if (child instanceof Element) child.remove();
    this.children = [];
    this.append(...items);
  }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  async dispatch(type) { for (const fn of this.listeners[type] || []) await fn({ preventDefault() {} }); }
  get isConnected() { return document.body.contains(this); }
  get form() { for (let at = this.parent; at; at = at.parent) if (at.tagName === "FORM") return at; return null; }
  // As some browsers do: a field given the cursor by a script starts at its beginning.
  focus() { document.activeElement = this; this.selectionStart = 0; this.selectionEnd = 0; }
  reportValidity() { return true; }
  setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; }
  // Every element under this one, in page order.
  all() { return this.children.filter((child) => child instanceof Element).flatMap((child) => [child, ...child.all()]); }
  field(name) { return this.all().find((element) => element.name === name) || null; }
}

const document = {
  hidden: false,
  body: new Element("body"),
  createElement: (tag) => new Element(tag),
  addEventListener() {},
};
document.activeElement = document.body;
const location = { pathname: "/board/", search: "", hash: "" };

const FIELDS = {
  date: { type: "choice", values: ["2026-12-06", "2026-12-13"], required: true, label: "Sunday" },
  gm: { type: "text", max: 40, required: true, label: "GM name" },
  seats: { type: "int", min: 1, max: 12, required: true, label: "Seats" },
  camera: { type: "bool", label: "Camera on" },
};
function state(tables) {
  return {
    app: { collections: { tables: { fields: FIELDS } } },
    me: { id: "u1", name: "Mara" },
    can_write: true,
    providers: [{ name: "fake", label: "Fake" }],
    records: { tables },
  };
}
const served = { state: state([]) };
const sent = [];
globalThis.fetch = async (url, options) => {
  if (options.method === "GET") return { status: 200, ok: true, json: async () => structuredClone(served.state) };
  sent.push({ method: options.method, url, body: JSON.parse(options.body || "null") });
  return { status: 201, ok: true, json: async () => ({ id: "made" }) };
};
Object.assign(globalThis, { document, location, setInterval: () => 0, clearInterval() {} });

const here = dirname(fileURLToPath(import.meta.url));
const source = readFileSync(join(here, "..", "corkboard", "assets", "client.js"));
const { host } = await import(`data:text/javascript;base64,${source.toString("base64")}`);
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

// --- a listener hears of changes, and of nothing else ---------------------
let calls = 0;
host.onState(() => { calls += 1; });
await settle();
check("the first state reaches a listener", calls === 1, calls);
await host.refresh();
await host.refresh();
check("a listener is not called again when nothing changed", calls === 1, calls);
served.state = state([{ id: "t1", updated: "1", data: { date: "2026-12-06", gm: "Odo", seats: 3, camera: false } }]);
await host.refresh();
check("a listener is called when the state changed", calls === 2, calls);
let late = 0;
host.onState(() => { late += 1; });
check("a listener added later is given the state at once", late === 1, late);
await settle();
check("and is not called a second time for the same state", late === 1, late);

// --- sign-in comes back to the address in view ------------------------------
const linkFor = () => host.signInPrompt().all().find((element) => element.tagName === "A").getAttribute("href");
location.hash = "#/2026-12-06";
check("a sign-in link carries the # part of the address",
  linkFor() === `/_host/login/fake?next=${encodeURIComponent("/board/#/2026-12-06")}`, linkFor());
location.hash = `#${"x".repeat(250)}`;
check("an address the host would refuse falls back to the pin's own",
  linkFor() === `/_host/login/fake?next=${encodeURIComponent("/board/")}`, linkFor().length);
location.hash = "#café";
check("as does one with characters the host does not take",
  linkFor() === `/_host/login/fake?next=${encodeURIComponent("/board/")}`, linkFor());
location.hash = "";

// --- a form's starting values ----------------------------------------------
const fresh = host.form("tables", { defaults: { gm: "Mara", seats: 4, camera: true } });
check("defaults fill a new entry's form",
  fresh.field("gm").value === "Mara" && fresh.field("seats").value === "4" && fresh.field("camera").checked === true,
  [fresh.field("gm").value, fresh.field("seats").value, fresh.field("camera").checked]);
fresh.field("gm").value = "Mara B";
await fresh.field("gm").dispatch("input");
const again = host.form("tables", { defaults: { gm: "Mara", seats: 4 } });
check("asking again gives the same form", again === fresh);
check("defaults do not overwrite what was typed", again.field("gm").value === "Mara B", again.field("gm").value);
const table = served.state.records.tables[0];
const editing = host.form("tables", { record: table, defaults: { gm: "Mara" } });
check("defaults are not used when editing an entry", editing.field("gm").value === "Odo", editing.field("gm").value);

// --- a field the page fixes --------------------------------------------------
const fixed = host.form("tables", { fixed: { date: "2026-12-06" }, defaults: { gm: "Mara", seats: 4 } });
check("a fixed field is left out of the form", fixed.field("date") === null);
check("the other fields stay, in order",
  fixed.all().filter((element) => element.name).map((element) => element.name).join() === "gm,seats,camera");
host.form("tables", { fixed: { date: "2026-12-13" } });
await fixed.dispatch("submit");
const post = sent.find((request) => request.method === "POST");
check("a fixed field is sent with the value last given", post && post.body.data.date === "2026-12-13", post && post.body);
check("along with what was typed", post && post.body.data.gm === "Mara B", post && post.body.data);

const open = host.form("tables", {});
check("without fixed, the field is back in its place",
  open.all().filter((element) => element.name).map((element) => element.name).join() === "date,gm,seats,camera");

// --- the cursor survives a redraw ---------------------------------------------
const page = new Element("div");
document.body.append(page);
const other = new Element("h2");
document.body.append(other);
let moveFocus = false;
host.onState(() => {
  page.replaceChildren(host.form("tables", { record: host.state.records.tables[0] }));
  if (moveFocus) other.focus();
});
await settle();
const typing = page.field("gm");
typing.focus();
typing.selectionStart = 2;
typing.selectionEnd = 2;
served.state = state([{ ...table, updated: "1" }, { id: "t2", updated: "1", data: { date: "2026-12-13", gm: "Bram", seats: 2, camera: true } }]);
await host.refresh();
check("the field in use keeps the cursor when a change redraws the page", document.activeElement === typing,
  document.activeElement.tagName);
check("at the place it was", typing.selectionStart === 2 && typing.selectionEnd === 2, [typing.selectionStart, typing.selectionEnd]);
moveFocus = true;
typing.focus();
served.state = state([{ ...table, updated: "1" }]);
await host.refresh();
check("a page that moves the cursor itself keeps its choice", document.activeElement === other, document.activeElement.tagName);

for (const line of failures) console.log(`FAIL ${line}`);
console.log(failures.length ? `${failures.length} failed` : "client behaviour ok");
process.exit(failures.length ? 1 : 0);
