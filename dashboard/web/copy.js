// Every fixed string the UI shows for an enum or error code. Nothing here comes from the snapshot's free text
// (the snapshot has none). Safety wording is kept to what the snapshot schema and the README state.

// Own-property lookup for every enum that arrives in the snapshot or an error: "constructor", "__proto__" and
// "toString" must never resolve to something inherited. Returns `fallback` for anything that is not an own key.
export function lookup(map, key, fallback = null) {
  return typeof key === "string" && Object.prototype.hasOwnProperty.call(map, key) ? map[key] : fallback;
}

export const CAVEAT = "Totals are recorded round-ups and committed orders, not verified fills.";

export const MODES = {
  demo: { label: "Demo", shape: "diamond", tone: "info", note: "Sample data from the demo fixtures, not your accounts." },
  dry_run: { label: "Dry run", shape: "ring", tone: "info", note: "Dry run is on." },
  paper: { label: "Paper", shape: "square", tone: "warn", note: "Paper trading account." },
  live: { label: "Live", shape: "circle", tone: "danger", note: "Live mode." },
};
export const MODE_UNKNOWN = { label: "Mode unknown", shape: "triangle", tone: "warn", note: "The snapshot did not report a mode." };

export const BLOCKERS = {
  paused: "Paused",
  disabled: "Disabled in config",
  dry_run: "Dry run is on",
  no_targets: "No targets set",
  invalid_targets: "Targets are invalid",
  pot_below_minimum: "Pot below the minimum",
  cap_reached: "Monthly cap reached",
  already_bought_this_week: "Already bought this week",
  config_invalid: "Config is invalid",
  cash_short: "Broker cash is short",
};

export const ALERTS = {
  relink: { label: "Bank needs to be linked again", hint: "Relink your bank, then refresh." },
  order_not_ours: { label: "An order in the account was not placed by Spare Change", hint: "Check your broker account." },
  order_dead_refunded: { label: "An order did not complete and was voided", hint: "" },
  cash_short: { label: "Broker cash was too low for a buy", hint: "Add cash to the broker account." },
  guardrail_block: { label: "A buy was blocked by the guardrails", hint: "" },
  other: { label: "Other alert (details are not exported)", hint: "" },
};

export const RUN_STATUSES = {
  not_buy_day: "Not a buy day", bought: "Bought", dry_run: "Dry run", no_targets: "No targets",
  cash_short: "Cash short", invalid: "Invalid", paused: "Paused", config_invalid: "Config invalid",
  error: "Error", disabled: "Disabled", pot_too_small: "Pot too small", cap_reached: "Monthly cap reached",
  market_closed: "Market closed", other: "Other",
};

export const STALE_REASONS = {
  never_run: "The invest job has never run.",
  run_old: "The last invest run was more than 3 days ago.",
  run_failed: "The last invest run failed.",
  paused: "Investing is paused.",
};

// What to do about each stale reason. The site cannot fix any of these itself.
export const STALE_NEXT = {
  never_run: "run the invest job once in your private copy, then press Refresh.",
  run_old: "check that the invest job is still running in your private copy, then press Refresh.",
  run_failed: "read the failed run's log in your private copy's GitHub Actions, then press Refresh.",
  paused: "to resume, change it in your spare-change settings. This site cannot.",
};

export const EXECUTION_STATES = {
  idle: "Idle",
  pending_submission: "Order pending submission",
  awaiting_reconciliation: "Awaiting reconciliation",
  partially_completed: "Partially completed",
  outcome_unknown: "Outcome unknown. Check your broker account",
  completed: "Completed",
};

export const NULL_REASONS = {
  not_available_yet: "Not available yet",
  no_data: "No data",
  not_applicable: "Not applicable",
  unreadable: "Unreadable",
};

// Transaction status: "In an order" means the round-up is covered by a buy order placed (oldest first), not a
// confirmed fill. Never "invested" or "filled".
export const TX_STATUS = {
  committed: { label: "In an order", shape: "circle", tone: "info" },
  waiting: { label: "Waiting for the next buy", shape: "ring", tone: "neutral" },
};
export const TX_STATUS_UNKNOWN = { label: "Status unknown", shape: "triangle", tone: "warn" };
export const TX_LEGEND = "Round-ups are matched to buy orders oldest first. An order placed is not a confirmed fill.";

export const STATE_SOURCES = { git: "Git (state branch)", directory: "Directory", fixture: "Fixture" };
export const FILL_STATES = { pending: "Pending", filled: "Filled", partial: "Partly filled", canceled: "Canceled", rejected: "Rejected" };

// Bridge error codes -> what happened and what to do. `code` is the site's code, or the exporter's detail code.
export const ERRORS = {
  state_empty: {
    title: "No state found yet",
    hint: "The state branch has no ledger. Run the invest job once, or preview the site with fixtures (see Set up below).",
    setup: true,
  },
  fetch_failed: {
    title: "Could not reach GitHub",
    hint: "Check your internet connection and git credentials, then retry.",
  },
  state_ref_missing: {
    title: "The state branch was not found",
    hint: "Check state_ref in site.toml and that the branch exists in your private copy.",
  },
  state_unreadable: {
    title: "The state could not be read",
    hint: "Run python -m spare_site doctor, then check the state branch and your git setup.",
  },
  remote_mismatch: {
    title: "Wrong repository",
    hint: "The repository's origin is not the one in expected_remote. Fix site.toml or the git remote.",
  },
  export_invalid: {
    title: "The exporter's own check failed",
    hint: "Update spare-change to a version that matches this site, then run doctor.",
  },
  git_unavailable: {
    title: "git was not found",
    hint: "Install git and make sure it is on your PATH, then restart the site.",
  },
  usage: {
    title: "The exporter was called wrongly",
    hint: "Your spare-change copy and this site are out of step. Run doctor and update both.",
  },
  timeout: {
    title: "The exporter took too long",
    hint: "It was stopped after 30 seconds. Check your connection and try again.",
  },
  output_too_large: {
    title: "The exporter output was too large",
    hint: "Update spare-change and this site, then retry.",
  },
  spawn_failed: {
    title: "The exporter could not be started",
    hint: "Check python and spare_path in site.toml, then run doctor.",
  },
  schema_invalid: {
    title: "The snapshot is not valid",
    hint: "It is missing required fields or has wrong types. Update spare-change, then run doctor.",
  },
  busy: {
    title: "A refresh is already running",
    hint: "Wait a few seconds and retry.",
  },
  bridge_error: {
    title: "The exporter failed",
    hint: "Run python -m spare_site doctor to see which step fails.",
  },
  server_unreachable: {
    title: "The site server did not answer",
    hint: "Make sure python -m spare_site is still running in your terminal, then retry.",
  },
  bad_response: {
    title: "The site server sent something unexpected",
    hint: "Restart python -m spare_site and reload this page.",
  },
  render_failed: {
    title: "This snapshot could not be displayed",
    hint: "It passed the basic check but a screen could not read it. Run doctor and update both repos.",
  },
};

export function errorInfo(error) {
  const code = error && typeof error.code === "string" ? error.code : "bridge_error";
  const detail = error && typeof error.detail_code === "string" ? error.detail_code : null;
  const key = detail && lookup(ERRORS, detail) ? detail : lookup(ERRORS, code) ? code : "bridge_error";
  return { key, code, ...ERRORS[key] };
}
