// Every fixed string the UI shows for an enum or error code. Nothing here comes from the snapshot's free text
// (the snapshot has none). Safety wording is kept to what the snapshot schema and the README state.

// Own-property lookup for every enum that arrives in the snapshot or an error: "constructor", "__proto__" and
// "toString" must never resolve to something inherited. Returns `fallback` for anything that is not an own key.
export function lookup(map, key, fallback = null) {
  return typeof key === "string" && Object.prototype.hasOwnProperty.call(map, key) ? map[key] : fallback;
}

export const CAVEAT = "Totals are recorded round-ups and orders placed, not confirmed fills.";

// Status marks: a word plus one shape, never a filled pill. Tones: positive (green ink), ink, muted, warn, danger.
// Modes are ink marks with distinct shapes; only an unknown mode is amber.
export const MODES = {
  demo: { label: "Sample data", shape: "diamond", tone: "ink", note: "Sample data from the demo fixtures, not your accounts." },
  dry_run: { label: "Dry run", shape: "ring", tone: "ink", note: "Dry run is on." },
  paper: { label: "Paper", shape: "square", tone: "ink", note: "Paper trading account." },
  live: { label: "Live", shape: "circle", tone: "ink", note: "Live mode." },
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
  order_dead_refunded: { label: "An order did not complete and was voided", hint: "Voided money goes back to the pot." },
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

// The hosted app (docs/adr/0012) runs the jobs itself, so the next step points at its own pages.
export const STALE_NEXT_HOSTED = {
  never_run: "the buy job runs every weekday. To run it now, use Run now on the Buy page under Setup.",
  run_old: "check the Buy page under Setup for the last run, then press Refresh.",
  run_failed: "see the Buy page under Setup for what happened, then press Refresh.",
  paused: "resume it on the Buy page under Setup.",
};
export const HOSTED_SETUP = [
  { href: "/account/", title: "Alpaca", text: "Connect your brokerage account and see its cash and positions." },
  { href: "/bank/", title: "Bank", text: "Link your bank with Plaid and sync your purchases." },
  { href: "/targets/", title: "Targets", text: "Choose how each buy is split. Saving needs your authenticator code." },
  { href: "/buy/", title: "Weekly buy", text: "Dry run or real orders, Run now, and Pause." },
  { href: "/activity/", title: "Activity", text: "Every sign-in, connection, sync, buy and switch." },
];

// "Order in progress" (the snapshot's execution_state). null is never idle: the site cannot tell.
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
  committed: { label: "In an order", shape: "circle", tone: "positive" },
  waiting: { label: "Waiting for the next buy", shape: "ring", tone: "muted" },
};
export const TX_STATUS_UNKNOWN = { label: "Status unknown", shape: "triangle", tone: "warn" };
export const TX_LEGEND = "Round-ups are matched to buy orders oldest first. An order placed is not a confirmed fill.";

export const STATE_SOURCES = { git: "Git (state branch)", directory: "Directory", fixture: "Fixture" };
// The broker's own order state. Owner decision: the screen never says "filled".
export const FILL_STATES = {
  pending: "Pending at the broker",
  filled: "Completed at the broker",
  partial: "Partly completed at the broker",
  canceled: "Canceled at the broker",
  rejected: "Rejected by the broker",
};

// Human names for the snapshot's nullable field paths (Setup, "Unavailable fields"). Anything else: "Other field".
export const FIELD_LABELS = {
  state_commit: "State commit",
  mode: "Mode",
  account_alias: "Account alias",
  "config.enabled": "Config: enabled",
  "config.dry_run": "Config: dry run",
  "config.multiplier": "Config: round-up multiplier",
  "config.buy_weekday": "Config: buy day",
  "config.monthly_cap_cents": "Config: monthly cap",
  "config.broker": "Config: broker",
  "config.bank": "Config: bank",
  "config.alpaca_env": "Config: Alpaca account type",
  "config.live_unlocked": "Config: live trading unlocked",
  month_room_cents: "Room left this month",
  cash_cents: "Broker cash",
  cash_as_of: "Broker cash, time reported",
  "next_buy.date": "Next buy: date",
  "next_buy.estimate_cents": "Next buy: estimate",
  "holdings.committed_bps": "Holdings: share of placed",
  "holdings.target_bps": "Holdings: target",
  "holdings.market_value_cents": "Holdings: market value",
  "valuation.day": "Valuation day",
  "valuation.populations_match": "Positions match the broker",
  "shadow.value_cents": "Same money in VTI: value",
  "recent_buys.fill_state": "Buys: state at the broker",
  "proposals.pending_count": "Proposals waiting",
  "last_run.day": "Last check: day",
  "last_run.at": "Last check: time",
  "last_run.status": "Last check: status",
  "last_run.ok": "Last check: result",
  "last_run.age_days": "Last check: age",
  "bank.status": "Bank link status",
  "bank.last_sync_at": "Bank: last sync",
  "bank.last_reconciliation_at": "Bank: last reconciliation",
  "bank.workflow_run_id": "Bank: workflow run",
  execution_state: "Order in progress",
  "transactions.weeks.paid_cents": "Purchases: week total paid",
  "transactions.rows.paid_cents": "Purchases: amount paid",
  "transactions.rows.merchant": "Purchases: store",
};
export const FIELD_OTHER = "Other field";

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

// ---------------------------------------------------------------- Connect tab
// Static text only. Nothing here comes from the snapshot, and nothing here is a key, token or example value.
export const CONNECT_NOTICE = "This site cannot link accounts, store keys, or place orders.";
export const CONNECT_SECRETS_NOTE = "This site cannot see whether your GitHub secrets exist. It never calls GitHub. Step 4 checks them from your own terminal.";
export const CONNECT_LINK_UNREPORTED = "Link status isn't reported yet.";
export const CONNECT_PAPER_NOTE = "Use an Alpaca paper key first.";
export const CONNECT_SECRET_NAMES = ["PLAID_CLIENT_ID", "PLAID_SECRET", "PLAID_ACCESS_TOKEN", "APCA_API_KEY_ID", "APCA_API_SECRET_KEY"];

export const CONNECT_COMMANDS = {
  login: "gh auth login",
  enroll: "python -m spare enroll",
  setup: "python -m spare setup",
  check: "gh secret list --env money",
};

export const CONNECT_STEPS = [
  { id: "open", title: "Open a terminal in your copy of the repository",
    text: "If the GitHub command line is not signed in yet, run this first.", command: CONNECT_COMMANDS.login },
  { id: "enroll", title: "Link your bank",
    text: "It asks for your Plaid client id and secret in the terminal first. Then Plaid Link opens in your browser on this computer. The token is saved to plaid/token.txt on this PC. This site never sees it.",
    command: CONNECT_COMMANDS.enroll },
  { id: "setup", title: "Store your keys",
    text: `Type each key in the terminal. It stays hidden as you type and goes straight to GitHub secrets. Never paste keys into this website. ${CONNECT_PAPER_NOTE} Setup may also ask about chat-bot and Claude keys. Those are not in use yet, so you can skip them.`,
    command: CONNECT_COMMANDS.setup },
  { id: "check", title: "Check the secret names",
    text: "You should see names such as PLAID_ACCESS_TOKEN, APCA_API_KEY_ID and APCA_API_SECRET_KEY, never values.",
    command: CONNECT_COMMANDS.check },
  { id: "refresh", title: "Refresh this page",
    text: "Click Refresh at the top. The status rows update after the next run.", command: null },
];

export const COPY_DONE = "Copied";
export const COPY_FALLBACK = "Copy is not available here. Select the command and copy it.";

export const BANK_NAMES = { plaid: "Plaid" };
export const BANK_STATUS = {
  connected: "Reported as connected",
  relink_required: "Relink needed",
  failed: "Last sync failed",
  unknown: "Unknown",
};
export const TARGETS_STATUS = { valid: "Targets are set", none: "No targets yet", invalid: "Targets are invalid" };

// Targets (ADR 0008). Fund names are static text, copied from allowlist/etfs.toml. Not advice.
export const FUND_NAMES = {
  VTI: "US total stock market", VOO: "S&P 500", VUG: "US large-cap growth", VTV: "US large-cap value",
  VB: "US small-cap", SCHD: "US dividend stocks", VEA: "International developed markets",
  VXUS: "Total international stock market", VWO: "Emerging markets", VNQ: "US real estate investment trusts",
  BND: "US total bond market", BNDX: "International bonds, dollar-hedged",
  VTIP: "Short-term inflation-protected Treasuries (TIPS)", SGOV: "0-3 month US Treasury bills", GLDM: "Physical gold",
};
export const FUND_NAME_UNKNOWN = "Allowed fund";
// {sym}, {cap} and {min} are filled in by render.js with symbols and numbers from the snapshot.
export const TARGET_CHECK_ERRORS = {
  over_etf_cap: "{sym} is over the {cap}% limit for one fund.",
  too_few_holdings: "Choose at least {min} funds.",
  not_allowed: "{sym} is not on the allowed list.",
  not_whole_percent: "{sym} must be a whole percent.",
  sum_not_100: "The percentages must add up to exactly 100.",
  stocks_disabled: "{sym} is an individual stock, and stocks are turned off.",
  over_stock_cap: "{sym} is over the limit for one stock.",
  stocks_total_over_cap: "Stocks together are over their limit.",
  weight_not_positive: "{sym} must be above 0.",
  other: "A guardrail refused these targets. Run spare targets check in a terminal to see which.",
};
export const TARGETS_INTRO = "Choose at least {min} funds, none above {cap}%. Use whole percents that add up to 100. This page only checks them against the guardrails. Saving happens in your terminal.";
export const TARGETS_NOT_ADVICE = "The fund list is the project's example allowlist. It is not advice.";
export const TARGETS_LOCKED = "Changes go through proposals and Approve. This page cannot change targets.";
export const TARGETS_NO_RULES = "This spare-change copy does not report its target rules. Update it to choose targets here.";
export const TARGETS_PASS = "These targets pass the guardrails. Nothing is saved yet.";
export const TARGETS_SAVE_HOW = "To save them, run this in a terminal in your spare-change copy. Add --expected-remote with your owner/repo unless SPARE_EXPECTED_REMOTE is set. It checks everything again and asks you to type SAVE.";
export const TARGETS_BAD_NUMBER = "Enter whole numbers from 0 to 100.";
export const TARGETS_EMPTY = "Enter a percentage for at least one fund.";
export const TARGETS_CHECKING = "Checking";
export const TARGETS_UNREACHABLE = "The check could not reach this site's server. Try again.";
export const BROKER_NAMES = { alpaca: "Alpaca" };
export const ALPACA_ENVS = { paper: "Paper account", live: "Live account" };

export function errorInfo(error) {
  const code = error && typeof error.code === "string" ? error.code : "bridge_error";
  const detail = error && typeof error.detail_code === "string" ? error.detail_code : null;
  const key = detail && lookup(ERRORS, detail) ? detail : lookup(ERRORS, code) ? code : "bridge_error";
  return { key, code, ...ERRORS[key] };
}
