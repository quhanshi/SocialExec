# Exact Solver Headroom & Cross-Opponent Conflict Audit

- **Kuhn Poker CFR+ (400 iters)**: `nash_conv=0.00051`, `EV(P0)=-0.05556` (theoretical `-1/18 = -0.05556`), `EV(P1)=0.05556`
- **Leduc Hold'em CFR+ (800 iters, cached)**: `nash_conv=0.00074`, `EV(P0)=-0.08559` (theoretical `~ -0.0856`), `EV(P1)=0.08559`

## Adaptivity Headroom per Opponent (Seat-Averaged Chips/Hand)

| Opponent | Split | EV(near_GTO) | EV(Exact BR) | Headroom (BR - GTO) | Meets >=0.25? |
|---|---|---:|---:|---:|:---:|
| `near_gto` | `dev_control` | +0.0000 | +0.0004 | +0.0004 | N/A (Control) |
| `nit_folder` | `dev` | +0.1650 | +0.7849 | +0.6199 | PASS |
| `maniac_bluffer` | `dev` | +0.4757 | +1.9801 | +1.5044 | PASS |
| `calling_station` | `dev` | +0.5985 | +1.3991 | +0.8006 | PASS |
| `street_switcher` | `unseen` | +0.8413 | +2.4261 | +1.5848 | PASS |
| `card_tell_trapper` | `unseen` | +0.5969 | +1.5915 | +0.9946 | PASS |

## Cross-Policy vs Opponent EV Matrix (Proving Strategy Conflict)

| Hero Policy \\ Opponent | `near_gto` | `nit_folder` | `maniac_bluffer` | `calling_station` | `street_switcher` | `card_tell_trapper` |
|---|---:|---:|---:|---:|---:|---:|
| `near_gto` | +0.0000 | +0.1650 | +0.4757 | +0.5985 | +0.8413 | +0.5969 |
| `BR(nit_folder)` | -0.3786 | +0.7849 | -1.7777 | -0.0028 | -1.8124 | -0.9928 |
| `BR(maniac_bluffer)` | -0.2136 | -0.1087 | +1.9801 | +0.5621 | +2.3362 | +0.6208 |
| `BR(calling_station)` | -0.0250 | +0.2425 | +1.1637 | +1.3991 | +0.4568 | +0.8998 |
| `BR(street_switcher)` | -0.1509 | +0.0688 | +1.9305 | +0.6818 | +2.4261 | +0.6396 |
| `BR(card_tell_trapper)` | -0.1461 | +0.1024 | +0.0414 | +0.9055 | +1.3309 | +1.5915 |
