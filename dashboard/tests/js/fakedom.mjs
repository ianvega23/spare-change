// Just enough DOM for web/dom.js, web/render.js and web/app.js. Text only; there is no HTML parser here on purpose.
export class Node {
  constructor() { this.parent = null; }
}
export class Text extends Node {
  constructor(data) { super(); this.data = String(data); }
  get textContent() { return this.data; }
  cloneNode() { return new Text(this.data); }
}
export class Element extends Node {
  constructor(tag) {
    super();
    this.tagName = tag;
    this.attrs = new Map();
    this.children = [];
    this.listeners = {};
    this.hidden = false;
  }
  setAttribute(k, v) { this.attrs.set(k, String(v)); }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  removeAttribute(k) { this.attrs.delete(k); }
  hasAttribute(k) { return this.attrs.has(k); }
  append(...nodes) {
    for (const n of nodes) {
      const node = typeof n === "string" ? new Text(n) : n;
      if (node.parent && node.parent.children) node.parent.children = node.parent.children.filter((c) => c !== node);
      node.parent = this;
      this.children.push(node);
    }
  }
  replaceChildren(...nodes) {
    for (const c of this.children) c.parent = null;
    this.children = [];
    this.append(...nodes);
  }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter((c) => c !== this); this.parent = null; }
  get firstElementChild() { return this.children.find((c) => c instanceof Element) || null; }
  get textContent() { return this.children.map((c) => c.textContent).join(""); }
  set textContent(v) { this.replaceChildren(...(String(v) === "" ? [] : [new Text(v)])); }
  contains(n) {
    for (let x = n; x; x = x.parent) if (x === this) return true;
    return false;
  }
  focus() { if (globalThis.document) globalThis.document.activeElement = this; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  click() { (this.listeners.click || []).forEach((f) => f()); }
  cloneNode(deep) {
    const el = new Element(this.tagName);
    for (const [k, v] of this.attrs) el.attrs.set(k, v);
    if (deep) el.append(...this.children.map((c) => c.cloneNode(true)));
    return el;
  }
}

function barTemplate() {
  const tpl = new Element("template");
  tpl.content = new Element("fragment");
  const svg = new Element("svg");
  svg.setAttribute("class", "bar");
  svg.setAttribute("aria-hidden", "true");
  for (const [cls, y, w, ht] of [["bar-track", 25, 10000, 50], ["bar-fill", 25, 0, 50], ["bar-tick", 0, 1, 100]]) {
    const r = new Element("rect");
    r.setAttribute("class", cls);
    r.setAttribute("x", 0);
    r.setAttribute("y", y);
    r.setAttribute("width", w);
    r.setAttribute("height", ht);
    svg.append(r);
  }
  tpl.content.append(svg);
  return tpl;
}

// Mirrors #tpl-chart in index.html: three grid lines, then the one bar that render.js clones per week.
function chartTemplate() {
  const tpl = new Element("template");
  tpl.content = new Element("fragment");
  const svg = new Element("svg");
  svg.setAttribute("class", "chart");
  svg.setAttribute("aria-hidden", "true");
  for (const y of [399, 200, 1]) {
    const l = new Element("line");
    l.setAttribute("class", "chart-grid");
    l.setAttribute("y1", y);
    svg.append(l);
  }
  const r = new Element("rect");
  r.setAttribute("class", "chart-bar");
  svg.append(r);
  tpl.content.append(svg);
  return tpl;
}

export function installDocument() {
  const bar = barTemplate();
  const chart = chartTemplate();
  globalThis.document = {
    createElement: (t) => new Element(t),
    createTextNode: (d) => new Text(d),
    getElementById: (id) => (id === "tpl-bar" ? bar : id === "tpl-chart" ? chart : null),
    activeElement: null,
  };
}

// The page shell from index.html, for app.js. Returns the elements by id.
export function installShell() {
  const bar = barTemplate();
  const byId = {};
  const el = (tag, id, attrs = {}) => {
    const e = new Element(tag);
    if (id) { e.setAttribute("id", id); byId[id] = e; }
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    return e;
  };
  const body = el("body");
  const chrome = el("header", "chrome");
  const nav = el("nav");
  for (const [href, route] of [["#/", "/"], ["#/holdings", "/holdings"], ["#/ledger", "/ledger"], ["#/setup", "/setup"]]) {
    nav.append(el("a", null, { href, "data-route": route }));
  }
  const refresh = el("button", "refresh", { type: "button" });
  refresh.append("Refresh");
  chrome.append(el("div", "mode"), el("div", "asof"), refresh, el("p", "status", { role: "status", tabindex: "-1" }), nav);
  body.append(chrome, el("div", "notices"), el("main", "main", { tabindex: "-1" }), el("footer", "caveat"));
  const find = (id) => {
    let hit = null;
    walk(body, (n) => { if (!hit && n instanceof Element && n.getAttribute("id") === id) hit = n; });
    return hit;
  };
  globalThis.document = {
    createElement: (t) => new Element(t),
    createTextNode: (d) => new Text(d),
    getElementById: (id) => (id === "tpl-bar" ? bar : find(id)),
    querySelectorAll: (sel) => (sel === "nav a" ? nav.children.slice() : []),
    activeElement: body,
    title: "",
    body,
  };
  return byId;
}

export function walk(node, fn) {
  fn(node);
  if (node.children) node.children.forEach((c) => walk(c, fn));
}
export function findAll(node, pred) {
  const out = [];
  walk(node, (n) => { if (n instanceof Element && pred(n)) out.push(n); });
  return out;
}
export function text(node) { return node.textContent; }
