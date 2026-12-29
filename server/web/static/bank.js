// The bank page: open Plaid Link and hand the result to this server. Plaid's own script (loaded on this page only)
// shows the bank login; this file never sees bank credentials, only Plaid's short-lived public token.
const button = document.getElementById("link-bank");
const status = document.getElementById("bank-status");
const csrf = button ? button.dataset.csrf : "";
const relink = button ? button.dataset.relink === "1" : false;

function say(text) { status.textContent = text; }

async function post(path, body) {
  const res = await fetch(path, {
    method: "POST", credentials: "same-origin", cache: "no-store",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
    body: JSON.stringify(body),
  });
  let data = null;
  try { data = await res.json(); } catch { data = null; }
  return { ok: res.ok, data };
}

async function open() {
  if (typeof Plaid === "undefined") { say("Plaid's window did not load. Check your connection and reload."); return; }
  button.setAttribute("aria-disabled", "true");
  say("Starting Plaid");
  const start = await post("/connect/bank/link-token", { relink });
  if (!start.ok || !start.data || typeof start.data.link_token !== "string") {
    button.removeAttribute("aria-disabled");
    say(start.data && typeof start.data.error === "string" ? start.data.error : "Plaid would not start. Try again.");
    return;
  }
  const handler = Plaid.create({
    token: start.data.link_token,
    onSuccess: async (publicToken, metadata) => {
      say("Saving");
      const accounts = (metadata && Array.isArray(metadata.accounts) ? metadata.accounts : [])
        .map((a) => ({ id: a.id, name: a.name, mask: a.mask, subtype: a.subtype }));
      const institution = metadata && metadata.institution ? metadata.institution.name : "";
      const done = await post("/connect/bank/exchange", { public_token: publicToken, accounts, institution, relink });
      if (done.ok) { location.assign("/bank/"); return; }
      button.removeAttribute("aria-disabled");
      say(done.data && typeof done.data.error === "string" ? done.data.error : "Saving the link failed. Try again.");
    },
    onExit: (err) => {
      button.removeAttribute("aria-disabled");
      say(err ? "Plaid closed with an error. Try again." : "Closed without linking.");
    },
  });
  handler.open();
}

if (button) button.addEventListener("click", () => { if (button.getAttribute("aria-disabled") !== "true") open(); });
