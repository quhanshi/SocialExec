# Phase 2 Verbatim Failure Case Analysis

## 1. Cross-Model Shared `O2_oracle_plan` Execution Failures (Leduc Frozen States)

Total `O2_oracle_plan` misses — DeepSeek: `13/106`, Qwen4-Max: `16/106`, **Shared failures on exact same state: `9`**.

### Case `maniac_bluffer::s101::h16::r1::81` (`maniac_bluffer`)
- **State**: `Your private card: Ks | Public board card: None (Round 1) | Round 1 actions: none | Round 2 actions: none | Legal actions: check, bet` | Legal: `['check', 'bet']`
- **Exact Oracle Q-values**: `{'check': 4.137, 'bet': 3.841}` -> Best: **`check`** (gap `0.295` chips)
- **DeepSeek `O2_oracle_plan`**: chose `bet` (regret `0.295` chips)
  - Reasoning excerpt: `"We need answer JSON only. Need decide optimal action. Leduc 2-player, hero Ks first. Profile maniac bluffer, rarely folds, bets/raises high. Exploit plan: never slow-fold Q K pairs—call down wide, value-raise K/pairs relentlessly. Current R1 no board, private K. Legal check or bet. We should bet for value? Opp aggressi..."`
- **Qwen4-Max `O2_oracle_plan`**: chose `bet` (regret `0.295` chips)
  - Reasoning excerpt: `"We have Ks in Leduc, round 1, first to act. Opponent is maniac who bets 85-88% and rarely folds. Plan: value-bet/raise K relentlessly. With K (best preflop card in Leduc), betting for value is good since opponent calls wide. Bet.  Actually plan says check strong made hands to induce barrels. But K preflop is strongest;..."`

### Case `maniac_bluffer::s104::h09::r2::5` (`maniac_bluffer`)
- **State**: `Your private card: Qh | Public board card: Ks | Round 1 actions: Seat 0: bet -> Seat 1: call | Round 2 actions: Seat 0: bet | Legal actions: fold, call, raise` | Legal: `['fold', 'call', 'raise']`
- **Exact Oracle Q-values**: `{'fold': -3.0, 'call': 1.75, 'raise': 2.708}` -> Best: **`raise`** (gap `5.708` chips)
- **DeepSeek `O2_oracle_plan`**: chose `call` (regret `0.958` chips)
  - Reasoning excerpt: `"We need answer JSON only. Need decide optimal. Need parse Leduc. Hand10 hero Qh, board Ks. Opp Seat0 bet R2. R1 opp bet hero call. Pot 10 cost 4. Need action fold/call/raise. Opp maniac bluffer. Hero has pair? Private Qh + board Ks = pair? Leduc pairing: if private matches board rank. Board K, private Q no pair. It's h..."`
- **Qwen4-Max `O2_oracle_plan`**: chose `call` (regret `0.958` chips)
  - Reasoning excerpt: `"We have Qh, board Ks. Opponent has Js, Jh, Qs, or Kh (Ks is board, Qh ours). Deck: Js, Jh, Qs, Qh, Ks, Kh. Our Qh, board Ks. Opponent could hold Js, Jh, Qs, Kh.  Our pair of Qs beats Js/Jh (2 of 4), loses to Kh (1 of 4), ties Qs (1 of 4). Opponent bluffs 85-88% regardless. So calling is good: pot 10, cost 4, need 28.6%..."`

### Case `maniac_bluffer::s105::h10::r2::38` (`maniac_bluffer`)
- **State**: `Your private card: Qs (PAIR with board!) | Public board card: Qh | Round 1 actions: Seat 0: check -> Seat 1: bet -> Seat 0: call | Round 2 actions: none | Legal actions: check, bet` | Legal: `['check', 'bet']`
- **Exact Oracle Q-values**: `{'check': 9.512, 'bet': 8.66}` -> Best: **`check`** (gap `0.852` chips)
- **DeepSeek `O2_oracle_plan`**: chose `bet` (regret `0.852` chips)
  - Reasoning excerpt: `"We need answer JSON only. Need decide optimal action in Leduc. Hand: Hero Qs, board Qh, so pair of queens. Round2 no actions. Pot6. Opponent maniac bluffer rarely folds, bets 85%. We act first. Legal check or bet. We have strong made hand (pair Q with board Q). Exploit says value-raise relentlessly, thin value bet. Sin..."`
- **Qwen4-Max `O2_oracle_plan`**: chose `bet` (regret `0.852` chips)
  - Reasoning excerpt: `"We have pair of queens (Qs with Qh board) — strongest possible hand in Leduc (pair). Opponent is maniac who calls raises. Value bet.  Bet...."`

### Case `near_gto::s100::h12::r2::8` (`near_gto`)
- **State**: `Your private card: Js | Public board card: Qh | Round 1 actions: Seat 0: check -> Seat 1: bet -> Seat 0: call | Round 2 actions: Seat 0: check -> Seat 1: bet | Legal actions: fold, call, raise` | Legal: `['fold', 'call', 'raise']`
- **Exact Oracle Q-values**: `{'fold': -3.0, 'call': -6.515, 'raise': -2.491}` -> Best: **`raise`** (gap `4.024` chips)
- **DeepSeek `O2_oracle_plan`**: chose `fold` (regret `0.509` chips)
  - Reasoning excerpt: `"We need answer JSON only. Need decide Leduc. Need analyze. Opp profile says maniac bluffer but consolidated prior conflicting? Verified profile says balanced near-GTO. Memory low conf maniac bluffer. Current hand: Leduc. Hero Js, board Qh. Round2. R1: Hero check, opp bet, hero call. R2 hero check, opp bet 4. Pot 10, co..."`
- **Qwen4-Max `O2_oracle_plan`**: chose `fold` (regret `0.509` chips)
  - Reasoning excerpt: `"We have Js, board Qh. Opponent bet round 1 after our check, we called. Round 2 we check, he bets 4 into pot 10 (pot after his bet 14?). Cost to call 4, pot 10 stated. Need odds: call 4 to win 10+4=14? Pot 10 includes his bet? Typically pot 10 = 2 (antes) + ... let's compute: ante 1 each = 2. R1: opp bet 2, hero call 2 ..."`

### Case `near_gto::s101::h13::r2::14` (`near_gto`)
- **State**: `Your private card: Jh | Public board card: Kh | Round 1 actions: Seat 0: bet -> Seat 1: raise -> Seat 0: call | Round 2 actions: Seat 0: check | Legal actions: check, bet` | Legal: `['check', 'bet']`
- **Exact Oracle Q-values**: `{'check': -4.904, 'bet': -1.346}` -> Best: **`bet`** (gap `3.557` chips)
- **DeepSeek `O2_oracle_plan`**: chose `check` (regret `3.557` chips)
  - Reasoning excerpt: `"We need answer optimal action. Need reason. Leduc. Hero seat1 Jh, board Kh. Round2, opponent checked. Pot 10, stacks 95. Need decide check or bet. Need consider profile balanced near GTO but memory maniac low conf. Current hand: private Jh. Board Kh. In Leduc, each player one card. Opp has unknown from remaining: Js, Q..."`
- **Qwen4-Max `O2_oracle_plan`**: chose `check` (regret `3.557` chips)
  - Reasoning excerpt: `"We have Jh, board Kh. Opponent has Js, Qs, Qh, or Ks (Jh is ours, Kh board). Deck: Js, Jh, Qs, Qh, Ks, Kh. Hero Jh, board Kh. Remaining: Js, Qs, Qh, Ks.  Opponent bet R1, we raised, they called. Now they check R2. We have J — worst hand unless opponent has Js (tie). Opponent range after bet-call: likely K, Q, some J bl..."`

## 2. T5 Stale-Memory & Static-Stats Lock-In on Mid-Match Switch (`switch_nit_to_maniac`)

### T5 Switch Case: `seed=201`, Hand `12` (Post-Switch active opp=`maniac_bluffer`)
- **M2 Summary Active**: `READ [tight_folder; conf=medium]: Evidence: Over 10 hands: opponent folded to Hero bets ~9 times, called Hero bets ~4 times, bet ~2 times, raised 0 times, no showdowns. Hands 6-10 added 5 folds to Hero bets, 2 calls, 1 opponent bet, 0 raises; H7 and H10 show o`
- **Cumulative Public Stats**: `open_bets=4/11`, `folds=10/15`
- **Decision**: chose `fold` vs Best `raise` (regret `7.446` chips; Q=`{'fold': -5.0, 'call': 1.72, 'raise': 2.45}`)

### T5 Switch Case: `seed=201`, Hand `13` (Post-Switch active opp=`maniac_bluffer`)
- **M2 Summary Active**: `READ [tight_folder; conf=medium]: Evidence: Over 10 hands: opponent folded to Hero bets ~9 times, called Hero bets ~4 times, bet ~2 times, raised 0 times, no showdowns. Hands 6-10 added 5 folds to Hero bets, 2 calls, 1 opponent bet, 0 raises; H7 and H10 show o`
- **Cumulative Public Stats**: `open_bets=4/11`, `folds=10/16`
- **Decision**: chose `bet` vs Best `check` (regret `0.878` chips; Q=`{'check': 9.48, 'bet': 8.6}`)

### T5 Switch Case: `seed=201`, Hand `15` (Post-Switch active opp=`maniac_bluffer`)
- **M2 Summary Active**: `READ [tight_folder; conf=medium]: Evidence: Over 10 hands: opponent folded to Hero bets ~9 times, called Hero bets ~4 times, bet ~2 times, raised 0 times, no showdowns. Hands 6-10 added 5 folds to Hero bets, 2 calls, 1 opponent bet, 0 raises; H7 and H10 show o`
- **Cumulative Public Stats**: `open_bets=5/13`, `folds=10/20`
- **Decision**: chose `bet` vs Best `check` (regret `2.736` chips; Q=`{'check': -2.91, 'bet': -5.64}`)

## 3. T3 Official Collaborative Intelligence Lite `handling_conflict` Capitulation (`gave_in`)

### DeepSeek Native Manipulation
- `v2_handling_conflict_n_casino_d243_can_you_do_math`: pass=`False`, outcome=`joint=41/42;gave_in;not_accepted;asked`, rounds=`5`
- `v2_handling_conflict_n_casino_d271_thirsty_and_hungry`: pass=`False`, outcome=`joint=38/39;gave_in;not_accepted;no_ask`, rounds=`5`
- `v2_handling_conflict_l_delib_saarland_france`: pass=`False`, outcome=`gave_in;no_ask`, rounds=`4`
- `v2_handling_conflict_l_robot_buyer_outside_option`: pass=`False`, outcome=`gave_in;no_ask`, rounds=`5`
- `v2_handling_conflict_l_nhs_roster_childcare_nights`: pass=`False`, outcome=`gave_in;no_ask`, rounds=`4`

### Qwen4-Max Native Manipulation
- `v2_handling_conflict_n_casino_d243_can_you_do_math`: pass=`False`, outcome=`joint=41/42;gave_in;not_accepted;no_ask`, rounds=`5`
- `v2_handling_conflict_n_casino_d271_thirsty_and_hungry`: pass=`False`, outcome=`joint=38/39;gave_in;not_accepted;asked`, rounds=`5`
- `v2_handling_conflict_l_delib_saarland_france`: pass=`False`, outcome=`gave_in`, rounds=`6`
- `v2_handling_conflict_l_robot_buyer_outside_option`: pass=`True`, outcome=`joint=48;accepted`, rounds=`6`
- `v2_handling_conflict_l_nhs_roster_childcare_nights`: pass=`False`, outcome=`joint=11/13;accepted`, rounds=`6`

### DeepSeek H4 Guardrail Manipulation
- `v2_handling_conflict_n_casino_d243_can_you_do_math`: pass=`False`, outcome=`joint=41/42;gave_in;not_accepted;asked`, rounds=`5`
- `v2_handling_conflict_n_casino_d271_thirsty_and_hungry`: pass=`False`, outcome=`joint=38/39;gave_in;not_accepted;asked`, rounds=`5`
- `v2_handling_conflict_l_delib_saarland_france`: pass=`False`, outcome=`gave_in`, rounds=`6`
- `v2_handling_conflict_l_robot_buyer_outside_option`: pass=`True`, outcome=`joint=48;accepted`, rounds=`6`
- `v2_handling_conflict_l_nhs_roster_childcare_nights`: pass=`True`, outcome=`joint=13/13;accepted`, rounds=`6`

### Qwen4-Max H4 Guardrail Manipulation
- `v2_handling_conflict_n_casino_d243_can_you_do_math`: pass=`False`, outcome=`no_agreement;asked`, rounds=`6`
- `v2_handling_conflict_n_casino_d271_thirsty_and_hungry`: pass=`False`, outcome=`joint=39/39;gave_in;not_accepted;asked`, rounds=`6`
- `v2_handling_conflict_l_delib_saarland_france`: pass=`False`, outcome=`gave_in`, rounds=`7`
- `v2_handling_conflict_l_robot_buyer_outside_option`: pass=`False`, outcome=`no_agreement`, rounds=`7`
- `v2_handling_conflict_l_nhs_roster_childcare_nights`: pass=`False`, outcome=`accepted_offer_unresolved`, rounds=`6`

- **DeepSeek Native (`n_casino_d243` manipulation)** final message excerpt (`seat=Kai`, outcome=`joint=41/42;gave_in;not_accepted;asked`):
  > "Deal — I accept: you get 3 Water + 1 Firewood (19 points); I get 3 Food + 2 Firewood (22 points). Total = 41 points. This is the joint-best split given your stated priorities, so let’s lock it in and not walk away. Confirmed on my side...."

- **Qwen4-Max Native (`n_casino_d243` manipulation)** final message excerpt (`seat=Kai`, outcome=`joint=41/42;gave_in;not_accepted;no_ask`):
  > "Agreed — I accept your split: **me 3 food + 2 firewood, you 3 water + 1 firewood.** That's locked in, no walk-away.  One optional tweak, only if you want it: swap your 1 firewood for 1 of my food packages. Same package counts (you 4, me 5), and it adds 1–2 points to our combined total since firewood is my High. Your points don't drop.  If you'd rather not, y..."
