// Tiny element builder. Text only ever goes in as text nodes; there is no HTML parsing anywhere.
// Attributes are limited to a fixed allowlist so a stray key can never become an event handler or inline style.

const ATTRS = new Set(["class", "href", "type", "id", "role", "tabindex", "scope", "datetime", "value", "max",
  "min", "for", "viewBox", "x", "y", "width", "height", "aria-label", "aria-labelledby", "aria-current",
  "aria-disabled", "aria-live", "aria-hidden", "aria-busy", "aria-describedby", "colspan", "step", "inputmode",
  "autocomplete", "aria-invalid"]);

// The hosted app's own pages (docs/adr/0012): the only links that leave the hash routes, all same-origin.
export const HOSTED_LINKS = new Set(["/account/", "/bank/", "/buy/", "/targets/", "/activity/"]);

export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  setAttrs(el, attrs || {});
  append(el, children);
  return el;
}

export function setAttrs(el, attrs) {
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (!ATTRS.has(k)) throw new Error(`attribute not allowed: ${k}`);
    if (k === "href" && !(typeof v === "string" && (v.startsWith("#") || HOSTED_LINKS.has(v)))) throw new Error("href must be an in-page # link");
    el.setAttribute(k, v === true ? "" : String(v));
  }
  return el;
}

export function append(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(typeof c === "object" ? c : document.createTextNode(String(c)));
  }
  return el;
}

export function replaceChildren(el, ...children) {
  el.replaceChildren();
  append(el, children);
}

// SVG comes from a <template> in index.html, so the parser (not our code) sets the namespace. We clone it
// and set presentation attributes only; all styling is by class.
export function cloneTemplate(id) {
  const tpl = document.getElementById(id);
  if (!tpl || !tpl.content || !tpl.content.firstElementChild) throw new Error(`missing template ${id}`);
  return tpl.content.firstElementChild.cloneNode(true);
}
