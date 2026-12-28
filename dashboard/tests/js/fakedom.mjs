// Just enough DOM for web/dom.js and web/render.js. Text only; there is no HTML parser here on purpose.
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
  }
  setAttribute(k, v) { this.attrs.set(k, String(v)); }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  removeAttribute(k) { this.attrs.delete(k); }
  hasAttribute(k) { return this.attrs.has(k); }
  append(...nodes) {
    for (const n of nodes) {
      const node = typeof n === "string" ? new Text(n) : n;
      node.parent = this;
      this.children.push(node);
    }
  }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter((c) => c !== this); this.parent = null; }
  get firstElementChild() { return this.children.find((c) => c instanceof Element) || null; }
  get textContent() { return this.children.map((c) => c.textContent).join(""); }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  click() { (this.listeners.click || []).forEach((f) => f()); }
  cloneNode(deep) {
    const el = new Element(this.tagName);
    for (const [k, v] of this.attrs) el.attrs.set(k, v);
    if (deep) el.append(...this.children.map((c) => c.cloneNode(true)));
    return el;
  }
}

export function installDocument() {
  const stack = new Element("template");
  stack.content = new Element("fragment");
  const svg = new Element("svg");
  svg.append(new Element("rect"));
  stack.content.append(svg);
  globalThis.document = {
    createElement: (t) => new Element(t),
    createTextNode: (d) => new Text(d),
    getElementById: (id) => (id === "tpl-stack" ? stack : null),
  };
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
