# Pump.fun 6H Paper Sprint (Dec 14): Free Entry, Top 10 Paid

[![make.fun bounty](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/yylunpdo/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/yylunpdo/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)

A deterministic paper-trading bot for the [make.fun](https://make.fun)
Pump.fun 6-hour replay bounty (pot: $2.00 USDC, top 10 paid). Paper
money only — no wallet, no network, no real funds.

## Strategy

Built from exploring this edition's dev dataset (24h of pump.fun
bonding-curve events) with a latency-aware simulator (2-slot delayed
fills, curve fees on both sides, tx fees):

- **Strict early entry first.** Buy only young coins (age ≤60 slots,
  ≤6 trades, 2–3 distinct buyers, sell volume ≤5% of buy volume)
  whose real reserves are in the 1.0–1.5 SOL band. That narrow band
  lost least in dev; wider or later entry bands lost clearly more,
  because the bot then buys after the pump leg and sells after the
  dump leg.
- **Guardrail pacing.** The minimum bar is a ≥0.01 SOL round trip on
  ≥20 coins with max drawdown ≤50%. The strict band alone misses 20
  round trips in a quiet window, so filters relax in tiers at
  30k/60k/85k slots if completed plus open round trips fall behind
  pace (10/17/22).
- **Small stakes.** `min(order cap, 0.02 SOL)` per buy, never below
  the 0.01 SOL guardrail minimum; at most 5 open positions on
  10 SOL capital keeps drawdown far under the guardrail.
- **Exits.** Take-profit +15%, stop-loss −40%, trailing stop armed at
  +10% trailing 7%, 300-slot time stop. Wide stops beat tight ones
  in dev: early-curve noise shakes out tight stops first.

## Dev test (honest)

Own protocol driver over the kit's dev dataset, split into four 6h
chunks, batches per slot, 2-slot fill latency, 1.25% curve fees per
side plus tx fees (not the official grader): chunk PnL
−0.010711 / +0.005136 / −0.015393 / −0.027452 SOL, mean
−0.012105 SOL per chunk — negative in three of four chunks.
Round trips 22/23/24/22 (guardrail ≥20 met in all chunks), max
drawdown ≤0.33% (guardrail ≤50%). Chunk 0 rerun replies were
byte-identical; an empty batch replies `orders: []`, exit 0.

Pure Python standard library; the vendored `vendor/makefun_bot.py`
shim from the competition kit speaks the `agent-fun/replay/v2`
hello/batch/orders protocol over stdin/stdout. Deterministic: no
clock, no randomness, no environment reads.

## Run

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

It reads `hello`/`batch` JSON lines on stdin and writes one reply of
orders per batch on stdout, echoing each batch's `seq`.

Built for make.fun — join with referral `8ynwkz68`: https://make.fun/?ref=8ynwkz68
