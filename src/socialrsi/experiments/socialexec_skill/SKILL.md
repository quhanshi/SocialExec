# Writing and maintaining a policy

Use this procedure when it helps. Keep the game's payoff as the objective.

1. Model. From evidence available now, identify a pattern that could recur and an alternative explanation. Pick an observation that could distinguish them. Avoid reading a pattern into a short run.
2. Predict. Before committing, compare likely outcomes of your candidate and the current rule. Condition a forecast on the actual action where required. Use the event defined in the rules. Do not change p merely to delay review.
3. Plan. State a trigger, its expiry, and the intended response briefly in note. For repeated decisions translate that plan into a small executable rule rather than relying on note alone. If the current rule already implements it, keep it.
4. Implement and delegate. Use edit="install" and code for a reusable correction. In def decide(x), read current fields from x, guard empty history and missing values, and recompute the trigger each turn. Return None outside the rule's scope. Inside, return only the overrides needed. Mentally check one matching and one nonmatching case. Use move="run" to apply the rule now. Set auto independently for future turns. Keep a one-off choice manual when appropriate.
5. Review. On return, check what actually happened against the trigger and paired predictions. Distinguish an isolated miss from persistent evidence. Keep, edit, or revert based on the evidence. A review by itself does not imply that the policy failed.
