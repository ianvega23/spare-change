# ADR 0016: money from orders that are too small is shared among the rest

Status: accepted, 2026-12-30. Owner's decision. Changes `spare/core/engine.split`.

## Context

Alpaca's minimum order is $1. Slices under the minimum were folded into the single most underweight holding. With 15
near-equal targets and $15.81, five slices of about 95 cents all landed in one fund: it got $5.86, the others $1.10.

## Decision

While any slice is under the minimum, drop the smallest one and share the whole amount again among the remaining
holdings, in proportion to how far each is below its target. The same buy now makes 14 orders of $1.01 to $1.18.

## Unchanged

Integer cents, slices that add up exactly to the amount, the minimum per order, no sells, holdings above target get
nothing, the same answer whatever the order of the targets, and every guard check on the finished plan. When no slice
is under the minimum, the result is the same as before. A fund left out stays below target, so later buys favor it.
