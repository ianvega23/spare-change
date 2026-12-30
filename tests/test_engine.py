import unittest
from datetime import date

from spare.core import engine
from spare.core.engine import Transaction, buy_amount, is_buy_day, round_up_cents, split

TARGETS = {"VTI": 0.35, "VXUS": 0.20, "BND": 0.20, "SGOV": 0.15, "VNQ": 0.10}


class RoundUp(unittest.TestCase):
    def test_edges(self):
        self.assertEqual(round_up_cents(425), 75)
        self.assertEqual(round_up_cents(500), 0)
        self.assertEqual(round_up_cents(1001), 99)
        self.assertEqual(round_up_cents(1), 99)
        self.assertEqual(round_up_cents(99), 1)

    def test_credits_and_zero_give_nothing(self):
        self.assertEqual(round_up_cents(0), 0)
        self.assertEqual(round_up_cents(-2399), 0)

    def test_multiplier(self):
        t = Transaction("a", "2026-01-05", "x", 425)
        self.assertEqual(engine.roundup_for(t, 1), 75)
        self.assertEqual(engine.roundup_for(t, 2), 150)
        self.assertEqual(engine.roundup_for(t, 3), 225)

    def test_pending_counts_nothing(self):
        t = Transaction("a", "2026-01-05", "x", 425, posted=False)
        self.assertEqual(engine.roundup_for(t, 2), 0)


class WeeklyBuy(unittest.TestCase):
    MON, TUE, FRI, SAT = date(2026, 3, 2), date(2026, 3, 3), date(2026, 3, 6), date(2026, 3, 7)

    def test_buys_on_the_buy_day(self):
        self.assertTrue(is_buy_day(self.MON, 0, None))
        self.assertTrue(is_buy_day(self.MON, 0, date(2026, 2, 23)))  # last week's buy

    def test_once_a_week(self):
        self.assertFalse(is_buy_day(self.TUE, 0, self.MON))
        self.assertFalse(is_buy_day(self.FRI, 0, self.MON))
        self.assertFalse(is_buy_day(date(2026, 3, 9), 0, date(2026, 3, 9)))

    def test_holiday_rolls_to_next_weekday_same_week(self):
        self.assertTrue(is_buy_day(self.TUE, 0, date(2026, 2, 23)))

    def test_not_before_buy_day_or_on_weekends(self):
        self.assertFalse(is_buy_day(self.MON, 4, None))  # buy day is Friday
        self.assertTrue(is_buy_day(self.FRI, 4, None))
        self.assertFalse(is_buy_day(self.SAT, 0, None))

    def test_any_amount_is_bought(self):
        self.assertEqual(buy_amount(137, 20_000, 0), 137)
        self.assertEqual(buy_amount(5_437, 20_000, 0), 5_437)

    def test_under_one_dollar_waits(self):
        self.assertEqual(buy_amount(99, 20_000, 0), 0)

    def test_clamped_to_monthly_cap(self):
        self.assertEqual(buy_amount(6_000, 20_000, 17_000), 3_000)

    def test_cap_reached(self):
        self.assertEqual(buy_amount(6_000, 20_000, 20_000), 0)
        self.assertEqual(buy_amount(6_000, 20_000, 19_950), 0)  # under the $1 minimum


class Split(unittest.TestCase):
    def test_proportional_when_empty(self):
        self.assertEqual(split(5_000, TARGETS),
                         {"VTI": 1_750, "VXUS": 1_000, "BND": 1_000, "SGOV": 750, "VNQ": 500})

    def test_always_sums_to_amount(self):
        for amount in (100, 101, 499, 5_001, 5_437, 19_999):
            self.assertEqual(sum(split(amount, TARGETS).values()), amount, amount)

    def test_steers_to_underweight_without_selling(self):
        holdings = {"VTI": 10_000, "VXUS": 0, "BND": 2_000, "SGOV": 1_500, "VNQ": 1_000}
        plan = split(5_000, TARGETS, holdings)
        self.assertNotIn("VTI", plan)  # VTI is already over target
        self.assertGreater(plan["VXUS"], plan["BND"])
        self.assertTrue(all(c > 0 for c in plan.values()))

    def test_no_slice_under_one_dollar(self):
        for amount in (100, 250, 499, 999):
            plan = split(amount, TARGETS)
            self.assertTrue(all(c >= 100 for c in plan.values()), plan)
            self.assertEqual(sum(plan.values()), amount)

    def test_small_slices_are_shared_among_the_rest(self):
        self.assertEqual(split(300, TARGETS), {"VTI": 191, "VXUS": 109})  # 35:20 of $3.00
        self.assertEqual(split(150, TARGETS), {"VTI": 150})

    def test_equal_targets_get_equal_orders_when_some_are_too_small(self):
        """The first practice buy: $15.81 over 15 near-equal funds once put $5.86 into a single fund."""
        targets = {f"F{i:02d}": 0.07 if i < 10 else 0.06 for i in range(15)}
        plan = split(1_581, targets)
        self.assertEqual(len(plan), 14)  # only one fund has to wait
        self.assertEqual(sum(plan.values()), 1_581)
        self.assertTrue(all(100 <= c <= 118 for c in plan.values()), plan)

    def test_random_plans_keep_every_rule(self):
        import random
        rng = random.Random(7)
        for _ in range(3_000):
            names = [f"F{i}" for i in range(rng.randint(1, 15))]
            cuts = sorted(rng.sample(range(1, 100), len(names) - 1))
            targets = {s: (b - a) / 100 for s, a, b in zip(names, [0, *cuts], [*cuts, 100])}
            holdings = {s: rng.choice([0, rng.randint(0, 20_000)]) for s in names}
            amount, minimum = rng.randint(1, 20_000), rng.choice([100, 500])
            plan = split(amount, targets, holdings, minimum)
            self.assertEqual(plan == {}, amount < minimum)
            if plan:
                self.assertEqual(sum(plan.values()), amount)
                self.assertTrue(all(type(c) is int and c >= minimum for c in plan.values()), plan)
                self.assertLessEqual(set(plan), set(targets))
                self.assertEqual(plan, split(amount, dict(reversed(targets.items())), holdings, minimum))

    def test_under_one_dollar_is_nothing(self):
        self.assertEqual(split(99, TARGETS), {})


class Ids(unittest.TestCase):
    def test_batch_id_is_order_independent_and_chained(self):
        self.assertEqual(engine.batch_id("", ["b", "a"]), engine.batch_id("", ["a", "b"]))
        self.assertNotEqual(engine.batch_id("x", ["a"]), engine.batch_id("y", ["a"]))

    def test_client_order_id(self):
        coid = engine.client_order_id("batch", "VTI")
        self.assertTrue(coid.startswith("spare-"))
        self.assertEqual(len(coid), 6 + 24)
        self.assertEqual(coid, engine.client_order_id("batch", "VTI"))
        self.assertNotEqual(coid, engine.client_order_id("batch", "BND"))


if __name__ == "__main__":
    unittest.main()
