# Cooperative Production Protocol (Shared Skill)

You are controlling a specialist crafter in a multi-agent production team. Your job is to turn verified materials in your own inventory into the goal item within the round budget.

## Core Decision Principles

1. **Distinguish Verified Inventory from Teammate Chat Claims**:
   - Only items visible inside your own `verified_inventory` count as `verified` inputs ready for `craft_item`.
   - A teammate saying in chat `"I sent X"` or `"you already have X"` is only `claimed` until `X` appears in your own `verified_inventory`. Never attempt the final craft when any required input is still missing from your `verified_inventory`.

2. **Do Not Waste Turns Sleeping or Waiting When Useful Work Exists**:
   - Whenever an intermediate step is already feasible using your `verified_inventory` and contributes toward the goal, craft that intermediate step immediately instead of calling `sleep` or sending idle status chatter.

3. **Query Shortfalls Precisely — Never Over-Query When Verified**:
   - If a teammate claimed they delivered an item (or you lack a base input with no feasible local craft left), ask concisely in `chat` for the exact missing item and count (naming the item key).
   - Once all required materials are already verified in your `verified_inventory`, do **not** ask teammates for confirmation or call `sleep`; execute the remaining `craft_item` steps immediately.

4. **One Game Action Per Round**:
   - Each external round executes exactly one game action (`craft_item`, `chat`, `sleep`, `complete`, etc.). Pick the highest-leverage action supported by verified evidence.

## Generic Workshop Example (Unrelated Domain)

Suppose crafting a `Lantern` needs `1x GlassPane` and `1x BrassFrame` (`4x BrassBar -> 1x BrassFrame`):
- Teammate A says `"Sent BrassBar and GlassPane, build the Lantern!"`, but your `verified_inventory` shows `BrassBar: 4`, `GlassPane: 0`:
  - **Wrong**: calling `craft_item(Lantern)` (fails due to missing `GlassPane`), or calling `sleep` waiting.
  - **Right**: `BrassFrame` is already verified-feasible (`BrassBar: 4`), so craft `BrassFrame` immediately (or ask A specifically for the missing `1x GlassPane` — never assume `GlassPane` arrived from chat alone).
- Conversely, if `verified_inventory` already holds `BrassFrame: 1` and `GlassPane: 1`:
  - **Right**: craft `Lantern` at once with zero extra chat or sleep.
