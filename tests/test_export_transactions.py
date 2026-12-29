"""ADR 0007: the `transactions` key (schema minor 1): sanitizer, schema, FIFO status, weeks, caps, fixtures."""
import copy
import datetime
import json
import pathlib
import random
import unittest

from spare.export import codes, fixtures, merchant, schema
from tests import test_export_build as eb

ROOT = pathlib.Path(__file__).resolve().parents[1]
GOLDENS = ROOT / "tests" / "fixtures" / "snapshots"
CONTRACT = ROOT / "dashboard" / "contract"
CANARY = "CANARY-STARBUCKS-4417"


def load(name="transactions"):
    return json.loads((GOLDENS / f"{name}.json").read_text(encoding="utf-8"))


# ---- the sanitizer ---------------------------------------------------------------------------------------

class Sanitizer(unittest.TestCase):
    def assertSafe(self, raw):
        out = merchant.sanitize(raw)
        if out is not None:
            self.assertRegex(out, merchant.MERCHANT_PATTERN.pattern)
            self.assertLessEqual(len(out), 40)
            self.assertEqual(out, out.strip())
            self.assertNotIn("  ", out)
        return out

    def test_hostile_inputs_come_out_safe(self):
        cases = {
            "<script>alert(1)</script>": "script alert(1) /script",
            "<img src=x onerror=alert(1)>": "img src x onerror alert(1)",
            "‮evil.exe": "evil.exe",                      # right-to-left override
            "a‪b‬⁦c⁩": "abc",              # other bidi controls
            "Cof​fee‍﻿": "Coffee",              # zero-width characters
            "\U0001F355 Pizza \U0001F600": "Pizza",            # emoji
            "\U0001F355\U0001F600": None,                      # nothing but emoji
            "Shop\nName": "ShopName",                          # newline is deleted
            "Shop\r\nName\tX": "ShopNameX",
            "{{7*7}} ${x} {% y %}": "7*7 x y",                 # template syntax
            "a\x00b": "ab",                                    # null byte
            "Café Über": "Cafe Uber",                # accents fold
            "ＣＯＯＫ": "COOK",                # fullwidth letters
            "A" * 10_240: "A" * 40,                            # 10 KB
            "  spaced   out  ": "spaced out",
            "": None, "   ": None, "<>": None, "​": None,
            "Joe's Diner & Bar #4": "Joe's Diner & Bar #4",
        }
        for raw, want in cases.items():
            with self.subTest(raw=raw[:30]):
                self.assertEqual(self.assertSafe(raw), want)

    def test_not_text_is_none(self):
        for raw in (None, 5, 5.5, True, [], {}, b"x"):
            self.assertIsNone(merchant.sanitize(raw))

    def test_cap_does_not_leave_a_trailing_space(self):
        out = merchant.sanitize("A" * 39 + " B")
        self.assertEqual(out, "A" * 39)

    def test_idempotent_and_fuzz(self):
        rng = random.Random(4417)
        pool = [chr(c) for c in list(range(0, 300)) + list(range(0x2000, 0x2070)) + [0xFEFF, 0x1F600, 0x10FFFF]]
        pool += list("<>{}\"'`\\ \n\t")
        for _ in range(500):
            raw = "".join(rng.choice(pool) for _ in range(rng.randint(0, 120)))
            out = self.assertSafe(raw)
            self.assertEqual(merchant.sanitize(out), out)

    def test_the_schema_pattern_is_the_sanitizer_pattern(self):
        snap = load()
        row = snap["transactions"]["weeks"][0]["rows"][0]
        for bad in ("<b>", "x" * 41, "", "tab\there", "{{x}}", "café", "a\nb", "a​b"):
            mutated = copy.deepcopy(snap)
            mutated["transactions"]["weeks"][0]["rows"][0]["merchant"] = bad
            with self.subTest(bad=bad[:10]):
                self.assertTrue(schema.validate(mutated))
        self.assertIsNotNone(row["merchant"])


# ---- the schema ------------------------------------------------------------------------------------------

class SchemaRules(unittest.TestCase):
    def rejects(self, snap, fragment=None):
        errors = schema.validate(snap)
        self.assertTrue(errors, "expected a rejection")
        if fragment:
            self.assertTrue(any(fragment in e for e in errors), errors)
        self.assertFalse(any(CANARY in e for e in errors))
        return errors

    def edit(self, fn, name="transactions"):
        snap = load(name)
        fn(snap["transactions"])
        return snap

    def test_goldens_are_minor_two_and_valid(self):
        self.assertEqual(schema.SCHEMA_MINOR, 2)
        for name in ("healthy", "stale", "paused", "dry_run", "relink", "transactions", "empty"):
            snap = load(name)
            self.assertEqual(snap["schema_minor"], 2, name)
            self.assertEqual(schema.validate(snap), [], name)
        self.assertEqual(load("empty")["transactions"], {"weeks": [], "older_weeks_omitted": False})

    def test_the_key_is_optional_and_minor_zero_cannot_have_it(self):
        snap = load()
        del snap["transactions"]
        for path in [p for p in snap["reasons"] if p.startswith("transactions.")]:
            del snap["reasons"][path]
        self.assertEqual(schema.validate(snap), [])
        del snap["target_rules"]  # minor 2's key: also absent from a minor-0 producer
        snap["schema_minor"] = 0
        self.assertEqual(schema.validate(snap), [])  # a minor-0 producer: key absent is fine
        snap = load()
        del snap["target_rules"]
        snap["schema_minor"] = 0
        self.rejects(snap, "transactions")
        self.rejects(self.edit(lambda t: None) | {"schema_minor": 3}, "schema_minor")

    def test_unknown_and_missing_keys(self):
        self.rejects(self.edit(lambda t: t.update(extra=1)), "extra")
        self.rejects(self.edit(lambda t: t["weeks"][0].update(txn_id="x")), "txn_id")
        self.rejects(self.edit(lambda t: t["weeks"][0]["rows"][0].update(id="x")), "id")
        self.rejects(self.edit(lambda t: t["weeks"][0]["rows"][0].update(txn_id="x")), "txn_id")
        self.rejects(self.edit(lambda t: t.pop("weeks")), "weeks")
        self.rejects(self.edit(lambda t: t["weeks"][0].pop("rows_omitted")), "rows_omitted")
        self.rejects(self.edit(lambda t: t["weeks"][0]["rows"][0].pop("status")), "status")
        self.rejects(self.edit(lambda t: t["weeks"][0]["rows"][0].pop("merchant")), "merchant")

    def test_floats_bools_strings_for_money_are_rejected(self):
        for bad in (12.5, 12.0, True, "100", -1):
            for key in ("paid_cents", "roundup_cents"):
                with self.subTest(bad=bad, key=key):
                    self.rejects(self.edit(lambda t: t["weeks"][1]["rows"][0].update({key: bad})))
            for key in ("paid_cents", "roundup_cents", "committed_cents", "count", "rows_omitted"):
                with self.subTest(bad=bad, week=key):
                    self.rejects(self.edit(lambda t: t["weeks"][1].update({key: bad})))

    def test_caps(self):
        def too_many_rows(t):
            week = t["weeks"][2]
            week["rows"] = [copy.deepcopy(week["rows"][0]) for _ in range(101)]
        self.rejects(self.edit(too_many_rows), "at most 100")

        def too_many_weeks(t):
            t["weeks"] = [copy.deepcopy(t["weeks"][0]) for _ in range(9)]
        self.rejects(self.edit(too_many_weeks), "at most 8")

        def too_many_in_total(t):
            row = t["weeks"][0]["rows"][0]
            t["weeks"] = []
            for i in range(5):  # 5 weeks x 100 rows is over the 400 total
                monday = datetime.date(2026, 1, 5) + datetime.timedelta(days=7 * (4 - i))
                iso = monday.isocalendar()
                week_row = dict(row, date=monday.isoformat(), status="waiting", paid_cents=None)
                t["weeks"].append({"week": f"{iso[0]}-W{iso[1]:02d}", "start": monday.isoformat(), "count": 100,
                                   "paid_cents": None, "roundup_cents": 100 * row["roundup_cents"],
                                   "committed_cents": 0, "rows_omitted": 0, "rows": [week_row] * 100})
        self.rejects(self.edit(too_many_in_total), "400")

    def test_week_label_start_and_order(self):
        for bad in ("2026-W5", "2026W10", "2026-w10", "2026-W54", "2026-W10 ", "<script>", 202610):
            with self.subTest(bad=bad):
                self.rejects(self.edit(lambda t: t["weeks"][0].update(week=bad)))
        self.rejects(self.edit(lambda t: t["weeks"][0].update(week="2026-W11")), "ISO week")
        self.rejects(self.edit(lambda t: t["weeks"][0].update(start="2026-03-03")), "Monday")
        self.rejects(self.edit(lambda t: t["weeks"][0].update(start="2026-02-30")), "date")
        self.rejects(self.edit(lambda t: t["weeks"].reverse()), "newest first")
        self.rejects(self.edit(lambda t: t["weeks"].insert(1, copy.deepcopy(t["weeks"][0]))), "newest first")

    def test_rows_sorted_and_inside_their_week(self):
        def swap(t):
            rows = t["weeks"][1]["rows"]
            rows[0], rows[-1] = rows[-1], rows[0]
        self.rejects(self.edit(swap), "sorted")
        self.rejects(self.edit(lambda t: t["weeks"][0]["rows"][0].update(date="2026-03-09")), "week")
        self.rejects(self.edit(lambda t: t["weeks"][0]["rows"][0].update(date="2026-02-29")), "date")

    def test_contradictions(self):
        self.rejects(self.edit(lambda t: t["weeks"][1].update(committed_cents=1)), "committed")
        self.rejects(self.edit(lambda t: t["weeks"][1].update(committed_cents=3999)), "committed")
        self.rejects(self.edit(lambda t: t["weeks"][1].update(roundup_cents=1)), "roundup")
        self.rejects(self.edit(lambda t: t["weeks"][1].update(count=99)), "count")
        self.rejects(self.edit(lambda t: t["weeks"][1].update(rows_omitted=3)), "count")
        self.rejects(self.edit(lambda t: t["weeks"][1].update(paid_cents=1)), "paid_cents")
        self.rejects(self.edit(lambda t: t["weeks"][1].update(count=0, rows_omitted=-1)))
        self.rejects(self.edit(lambda t: t["weeks"][1]["rows"][0].update(status="invested")), "status")
        self.rejects(self.edit(lambda t: t["weeks"][1]["rows"][0].update(status="filled")), "status")
        self.rejects(self.edit(lambda t: t.update(older_weeks_omitted=True)), "older_weeks_omitted")
        self.rejects(self.edit(lambda t: t.update(older_weeks_omitted=1)), "older_weeks_omitted")

    def test_omitted_rows_loosen_the_sums_but_not_the_ceiling(self):
        def omit(t):
            week = t["weeks"][1]
            week["rows"] = week["rows"][:2]
            week["rows_omitted"] = week["count"] - 2
        snap = self.edit(omit)
        self.assertEqual(schema.validate(snap), [])
        snap["transactions"]["weeks"][1]["committed_cents"] = snap["transactions"]["weeks"][1]["roundup_cents"] + 1
        self.rejects(snap, "committed")

    def test_null_needs_a_reason_and_the_right_one(self):
        for path in ("transactions.rows.paid_cents", "transactions.rows.merchant", "transactions.weeks.paid_cents"):
            self.assertIn(path, schema.NULLABLE)
            self.assertEqual(schema.NULLABLE[path], frozenset({"no_data"}))
        snap = load()
        self.assertEqual(snap["reasons"]["transactions.rows.paid_cents"], "no_data")
        self.assertEqual(snap["reasons"]["transactions.weeks.paid_cents"], "no_data")
        for path in ("transactions.rows.paid_cents", "transactions.weeks.paid_cents"):
            bad = load()
            del bad["reasons"][path]
            self.rejects(bad, path)
            bad = load()
            bad["reasons"][path] = "unreadable"
            self.rejects(bad, path)
        bad = load()
        bad["transactions"]["weeks"][1]["rows"][0]["merchant"] = None  # a null without a reason
        self.rejects(bad, "merchant")
        bad = load("healthy")
        bad["reasons"]["transactions.rows.merchant"] = "no_data"  # a reason without a null
        self.rejects(bad, "reasons")
        bad = load()
        bad["transactions"]["weeks"][1]["rows"][0]["paid_cents"] = 0  # 0 is not "unknown"
        self.rejects(bad, "paid_cents")

    def test_null_week_paid_must_match_the_rows(self):
        snap = load()
        snap["transactions"]["weeks"][0]["paid_cents"] = 9575 * 3  # a row in that week has no amount
        self.rejects(snap, "paid_cents")

    def test_status_codes_are_closed(self):
        self.assertEqual(codes.TXN_STATUSES, ("committed", "waiting"))

    def test_errors_never_echo_the_value(self):
        for value in (CANARY, "<script>x</script>"):
            snap = load()
            snap["transactions"]["weeks"][0]["rows"][0]["merchant"] = value + "!" * 50
            snap["transactions"]["weeks"][0]["week"] = value
            self.rejects(snap)
            self.assertFalse(any(value in e for e in schema.validate(snap)))


# ---- the exporter ----------------------------------------------------------------------------------------

def ru(day, cents, txn, paid=True, merchant_name="Example Fuel"):
    event = {"type": "roundup", "at": f"{day}T09:00:00+00:00", "txn_id": txn, "date": day, "cents": cents}
    if paid:
        event["amount_cents"] = 10_000 - cents if paid is True else paid
    if merchant_name is not None:
        event["merchant"] = merchant_name
    return event


def buy(day, cents, n, symbol="VTI"):
    return {"type": "buy", "at": f"{day}T14:30:00+00:00", "date": day, "batch_id": f"b{n}", "symbol": symbol,
            "notional_cents": cents, "client_order_id": f"spare-{n}", "status": "filled"}


def void(n):
    return {"type": "reconciled", "at": "2026-03-05T10:00:00+00:00", "client_order_id": f"spare-{n}",
            "void": True, "status": "canceled"}


class Exporter(eb.Base):
    def ledger(self, events, as_of="2026-03-04"):
        self.make("empty")
        self.put("ledger.jsonl", "".join(json.dumps(e) + "\n" for e in events))
        return self.snap(as_of=as_of)

    def status_by_txn(self, snap, order):
        """{date+merchant: status} is awkward; tests give each round-up a unique date instead."""
        return {r["date"]: r["status"] for w in snap["transactions"]["weeks"] for r in w["rows"]}

    # status (first in, first out)

    def test_no_buy_means_everything_is_waiting(self):
        snap = self.ledger([ru("2026-03-02", 300, "a"), ru("2026-03-03", 300, "b")])
        self.assertEqual(set(self.status_by_txn(snap, None).values()), {"waiting"})
        self.assertEqual(snap["transactions"]["weeks"][0]["committed_cents"], 0)

    def test_a_buy_smaller_than_the_pot_gives_a_mixed_result_and_a_straddler_waits(self):
        events = [ru("2026-03-02", 300, "a"), ru("2026-03-03", 300, "b"), ru("2026-03-04", 300, "c"),
                  buy("2026-03-04", 500, 1)]
        got = self.status_by_txn(self.ledger(events), None)
        self.assertEqual(got, {"2026-03-02": "committed", "2026-03-03": "waiting", "2026-03-04": "waiting"})
        events[-1] = buy("2026-03-04", 600, 1)  # covers exactly the first two
        snap = self.ledger(events)
        self.assertEqual(self.status_by_txn(snap, None),
                         {"2026-03-02": "committed", "2026-03-03": "committed", "2026-03-04": "waiting"})
        week = snap["transactions"]["weeks"][0]
        self.assertEqual((week["committed_cents"], week["roundup_cents"]), (600, 900))

    def test_a_voided_buy_returns_its_rows_to_waiting(self):
        events = [ru("2026-03-02", 300, "a"), ru("2026-03-03", 300, "b"), buy("2026-03-04", 600, 1)]
        self.assertEqual(set(self.status_by_txn(self.ledger(events), None).values()), {"committed"})
        snap = self.ledger(events + [void(1)])
        self.assertEqual(set(self.status_by_txn(snap, None).values()), {"waiting"})
        self.assertEqual(snap["pot_cents"], 600)  # the same ledger view the pot uses

    def test_round_ups_from_other_weeks_count_toward_the_running_sum(self):
        events = [ru("2026-02-24", 400, "old"), ru("2026-03-02", 300, "a"), ru("2026-03-03", 300, "b"),
                  buy("2026-03-04", 800, 1)]  # covers the old week (400) and the first of this week (300)
        snap = self.ledger(events)
        self.assertEqual(self.status_by_txn(snap, None), {"2026-02-24": "committed", "2026-03-02": "committed",
                                                          "2026-03-03": "waiting"})
        self.assertEqual([w["week"] for w in snap["transactions"]["weeks"]], ["2026-W10", "2026-W09"])

    def test_status_follows_append_order_not_date_order(self):
        events = [ru("2026-03-03", 300, "a"), ru("2026-03-02", 300, "b"), buy("2026-03-04", 300, 1)]
        got = self.status_by_txn(self.ledger(events), None)
        self.assertEqual(got, {"2026-03-03": "committed", "2026-03-02": "waiting"})

    def test_a_late_posted_older_transaction_lands_in_its_own_week_and_waits(self):
        events = [ru("2026-02-25", 400, "a"), buy("2026-03-02", 400, 1), ru("2026-03-02", 300, "b"),
                  ru("2026-02-26", 200, "late")]
        snap = self.ledger(events)
        old = snap["transactions"]["weeks"][1]
        self.assertEqual(old["week"], "2026-W09")
        self.assertEqual([(r["date"], r["status"]) for r in old["rows"]],
                         [("2026-02-26", "waiting"), ("2026-02-25", "committed")])

    def test_same_day_rows_keep_ledger_order(self):
        events = [ru("2026-03-02", 100, "a", merchant_name="First"), ru("2026-03-02", 200, "b", merchant_name="Second"),
                  ru("2026-03-02", 300, "c", merchant_name="Third")]
        rows = self.ledger(events)["transactions"]["weeks"][0]["rows"]
        self.assertEqual([r["merchant"] for r in rows], ["First", "Second", "Third"])

    # dates

    def test_sunday_and_monday_are_different_weeks(self):
        snap = self.ledger([ru("2026-03-01", 100, "a"), ru("2026-03-02", 200, "b")])
        weeks = snap["transactions"]["weeks"]
        self.assertEqual([(w["week"], w["start"], w["count"]) for w in weeks],
                         [("2026-W10", "2026-03-02", 1), ("2026-W09", "2026-02-23", 1)])
        self.assertEqual(snap["roundups_week_cents"], 200)  # the same week rule as roundups_week_cents

    def test_year_boundary_week_53_and_week_1(self):
        events = [ru("2026-12-31", 100, "a"), ru("2027-01-01", 200, "b"), ru("2027-01-03", 300, "c"),
                  ru("2027-01-04", 400, "d"), ru("2025-12-29", 500, "e")]
        snap = self.ledger(events, as_of="2027-01-05")
        got = {w["week"]: (w["start"], w["count"], w["roundup_cents"]) for w in snap["transactions"]["weeks"]}
        self.assertEqual(got, {"2027-W01": ("2027-01-04", 1, 400), "2026-W53": ("2026-12-28", 3, 600),
                               "2026-W01": ("2025-12-29", 1, 500)})
        self.assertEqual([w["week"] for w in snap["transactions"]["weeks"]],
                         ["2027-W01", "2026-W53", "2026-W01"])

    def test_week_totals_agree_with_roundups_week_cents(self):
        snap = self.ledger([ru("2026-03-02", 100, "a"), ru("2026-03-04", 250, "b"), ru("2026-02-27", 999, "c")])
        self.assertEqual(snap["transactions"]["weeks"][0]["roundup_cents"], snap["roundups_week_cents"])

    # caps

    def test_eight_weeks_at_most(self):
        events = [ru(f"2026-0{m}-{d:02d}", 100, f"t{m}{d}") for m in (1, 2) for d in (5, 12, 19, 26)] + [
            ru("2026-03-02", 100, "t9")]
        snap = self.ledger(events)
        self.assertEqual(len(snap["transactions"]["weeks"]), 8)
        self.assertTrue(snap["transactions"]["older_weeks_omitted"])
        self.assertEqual(snap["transactions"]["weeks"][0]["week"], "2026-W10")
        snap = self.ledger(events[:8])
        self.assertFalse(snap["transactions"]["older_weeks_omitted"])

    def test_row_caps_keep_the_week_totals_over_all_rows(self):
        events = [ru("2026-03-02", 100 + i, f"t{i}", merchant_name=None) for i in range(150)]
        snap = self.ledger(events)
        week = snap["transactions"]["weeks"][0]
        self.assertEqual((len(week["rows"]), week["rows_omitted"], week["count"]), (100, 50, 150))
        self.assertEqual(week["roundup_cents"], sum(100 + i for i in range(150)))
        self.assertEqual(week["paid_cents"], sum(10_000 - 100 - i for i in range(150)))

    def test_the_total_row_cap_is_400(self):
        events = []
        for w in range(5):
            day = f"2026-02-{2 + 7 * w:02d}" if w < 4 else "2026-03-02"
            events += [ru(day, 100, f"w{w}-{i}") for i in range(100)]
        snap = self.ledger(events)
        weeks = snap["transactions"]["weeks"]
        self.assertEqual(sum(len(w["rows"]) for w in weeks), 400)
        self.assertEqual(sum(w["count"] for w in weeks), 500)
        self.assertEqual(sum(w["rows_omitted"] for w in weeks), 100)

    # missing data

    def test_missing_amount_is_null_with_a_reason_not_zero(self):
        snap = self.ledger([ru("2026-03-02", 100, "a", paid=False), ru("2026-03-03", 200, "b")])
        week = snap["transactions"]["weeks"][0]
        self.assertIsNone(week["paid_cents"])
        self.assertEqual([r["paid_cents"] for r in week["rows"]], [9800, None])
        self.assertEqual(snap["reasons"]["transactions.rows.paid_cents"], "no_data")
        self.assertEqual(snap["reasons"]["transactions.weeks.paid_cents"], "no_data")
        for bad in ("12.5", 12.5, 0, -5, [1]):
            snap = self.ledger([ru("2026-03-02", 100, "a", paid=bad)] if bad != 0 else
                               [dict(ru("2026-03-02", 100, "a", paid=False), amount_cents=0)])
            self.assertIsNone(snap["transactions"]["weeks"][0]["rows"][0]["paid_cents"], bad)

    def test_missing_or_empty_merchant_is_null_with_a_reason(self):
        snap = self.ledger([ru("2026-03-02", 100, "a", merchant_name=None), ru("2026-03-03", 100, "b", merchant_name="\U0001F355")])
        self.assertEqual([r["merchant"] for r in snap["transactions"]["weeks"][0]["rows"]], [None, None])
        self.assertEqual(snap["reasons"]["transactions.rows.merchant"], "no_data")

    def test_empty_ledger_has_no_weeks(self):
        self.make("empty")
        self.assertEqual(self.snap(as_of="2026-03-02")["transactions"], {"weeks": [], "older_weeks_omitted": False})

    # leaks

    def test_hostile_merchants_never_reach_the_output_unsafe(self):
        hostile = ["<script>alert(1)</script>", "‮evil", "a​b", "\U0001F355", "x" * 6_000,
                   "new\nline", "{{7*7}}", "nul\x00l"]
        events = [ru(f"2026-03-0{1 + i}", 100, f"t{i}", merchant_name=m) for i, m in enumerate(hostile)]
        text = json.dumps(self.ledger(events))
        for needle in ("<", ">", "\\u202e", "\\u200b", "{{", "\\n", "\\u0000", "\\ud83c"):
            self.assertNotIn(needle, text)

    def test_canary_merchant_appears_only_at_the_merchant_path(self):
        events = [ru("2026-03-02", 100, "a", merchant_name=CANARY), ru("2026-03-03", 100, "b")]
        snap = self.ledger(events)
        found = []

        def walk(node, path):
            if isinstance(node, dict):
                for k, v in node.items():
                    walk(v, path + [k])
            elif isinstance(node, list):
                for i, v in enumerate(node):
                    walk(v, path + [i])
            elif isinstance(node, str) and CANARY in node:
                found.append([p if isinstance(p, str) else "[]" for p in path])
        walk(snap, [])
        self.assertEqual(found, [["transactions", "weeks", "[]", "rows", "[]", "merchant"]])
        for key in snap["reasons"]:
            self.assertNotIn(CANARY, key)

    def test_canary_planted_in_every_other_field_never_appears(self):
        self.make()
        out = []
        for i, line in enumerate(pathlib.Path(self.dir, "ledger.jsonl").read_text().splitlines()):
            e = json.loads(line)
            if e["type"] == "roundup":
                e["txn_id"] = f"{CANARY}-{i}"
                e["merchant"] = "Plain Shop"
            elif e["type"] == "buy":
                e["batch_id"] = f"{CANARY}-b{i // 5}"
                e["client_order_id"] = f"{CANARY}-{i}"
                e["status"] = CANARY
            out.append(e)
        out.append({"type": "alert", "at": "2026-03-04T10:00:00+00:00", "message": CANARY, "kind": CANARY})
        out.append({"type": "proposal", "at": "2026-03-04T10:00:00+00:00", "summary": CANARY, "note": CANARY})
        out.append({"type": "decision", "at": "2026-03-04T10:00:00+00:00", "reason": CANARY})
        self.put("ledger.jsonl", "".join(json.dumps(e) + "\n" for e in out))
        self.put("flags.json", json.dumps({"paused": False, "note": CANARY}))
        self.put("last_run.json", json.dumps({"ok": True, "status": CANARY, "day": "2026-03-04",
                                              "at": "2026-03-04T14:00:00+00:00", "message": CANARY}))
        snap = self.snap()
        self.assertNotIn(CANARY, json.dumps(snap))
        self.assertNotIn("CANARY", json.dumps(snap))

    def test_no_ids_are_exported(self):
        snap = self.ledger([ru("2026-03-02", 100, "txn-secret-123"), buy("2026-03-04", 100, 7)])
        text = json.dumps(snap)
        for needle in ("txn-secret-123", "txn_id", "client_order_id", "batch", "spare-7"):
            self.assertNotIn(needle, text)
        keys = set()
        for w in snap["transactions"]["weeks"]:
            keys |= set(w) | {k for r in w["rows"] for k in r}
        self.assertEqual(keys, {"week", "start", "count", "paid_cents", "roundup_cents", "committed_cents",
                                "rows_omitted", "rows", "date", "merchant", "status"})

    def test_cli_schema_lists_the_new_paths(self):
        code, out, err = eb.run(["--schema"])
        self.assertEqual((code, err), (0, ""))
        info = json.loads(out)
        self.assertEqual(info["schema_minor"], 2)
        self.assertEqual(info["optional_top_keys"], ["transactions", "target_rules"])
        self.assertEqual(info["enums"]["txn_statuses"], ["committed", "waiting"])
        self.assertIn("transactions.rows.merchant", info["nullable"])


# ---- fixtures and the contract copies ----------------------------------------------------------------------

class FixturesAndContract(unittest.TestCase):
    def merchants(self, snap):
        return {r["merchant"] for w in snap["transactions"]["weeks"] for r in w["rows"] if r["merchant"]}

    def test_transactions_scenario_has_the_cases_the_ui_needs(self):
        snap = load()
        weeks = snap["transactions"]["weeks"]
        self.assertGreaterEqual(len(weeks), 3)
        mixed = [w for w in weeks if 0 < w["committed_cents"] < w["roundup_cents"]]
        self.assertTrue(mixed, "a week that is part committed, part waiting")
        self.assertTrue(any(r["paid_cents"] is None for w in weeks for r in w["rows"]), "a null paid_cents row")
        self.assertTrue(any(b["voided"] for b in snap["recent_buys"]), "a voided buy")
        self.assertEqual(snap["pot_cents"], 2975)

    def test_fixture_merchants_are_the_invented_list_only(self):
        allowed = set(fixtures.MERCHANTS)
        self.assertEqual(allowed, {"Corner Bakery Demo", "Example Fuel", "Sample Grocer", "Demo Books"})
        for folder in (GOLDENS, CONTRACT):
            for path in sorted(folder.glob("*.json")):
                snap = json.loads(path.read_text(encoding="utf-8"))
                if "transactions" in snap:
                    self.assertLessEqual(self.merchants(snap), allowed, path.name)

    def test_the_canary_check_on_the_real_fixtures(self):
        for folder in (GOLDENS, CONTRACT):
            for path in sorted(folder.glob("*.json")):
                text = path.read_text(encoding="utf-8").lower()
                for needle in ("canary", "starbucks", "fixture-0", "txn_id", "client_order_id"):
                    self.assertNotIn(needle, text, path.name)
                self.assertNotRegex(text, r"spare-[0-9a-f]{20}", path.name)

    def test_contract_copies_are_the_goldens(self):
        for name in fixtures.SCENARIOS + ("incompatible",):
            self.assertEqual((CONTRACT / f"{name}.json").read_bytes().replace(b"\r\n", b"\n"),
                             (GOLDENS / f"{name}.json").read_bytes().replace(b"\r\n", b"\n"), name)

    def test_the_minimal_contract_stub_has_no_transactions(self):
        stub = json.loads((CONTRACT / "healthy.minimal.json").read_text(encoding="utf-8"))
        self.assertNotIn("transactions", stub)
        self.assertEqual(stub["schema_minor"], 0)
        compat = json.loads((CONTRACT / "COMPAT.json").read_text(encoding="utf-8"))
        self.assertEqual(compat["snapshot_schema_minor"], schema.SCHEMA_MINOR)
        self.assertIn("transactions", compat["goldens"]["files"])


if __name__ == "__main__":
    unittest.main()
