"""Interpret the coverage of a distinguish() result, without guessing missing facts."""


def coverage(table):
    """Explain limits of the comparison. Never infer the truth of any hypothesis."""
    if not table:
        return "No candidate actions supplied."
    counts = [(v["pairs"], v["conflicts"], v["unknown"]) for v in table.values()]
    if len({p for p, _, _ in counts}) != 1 or any(
        min(p, c, u) < 0 or c + u > p for p, c, u in counts
    ):
        raise ValueError("Inconsistent comparison counts")
    if counts[0][0] == 0:
        return ("No modeled pair needs different decisions. This check cannot discriminate actions. "
                "Consider a plausible way the leading choice could fail.")
    notes = []
    if len(counts) < 2:
        notes.append("One candidate only. No comparison with an alternative.")
    elif len(set(counts)) == 1:
        notes.append("All candidates tie on counts. They may still fail on different pairs.")
    if any(u for _, _, u in counts):
        notes.append("Missing observations leave pairs unresolved, even at zero conflicts.")
    if any(c for _, c, _ in counts):
        notes.append("A witness is a shared possible reply. Which missing detail would separate that pair?")
    if any(c == u == 0 for _, c, u in counts):
        notes.append("Zero conflicts depend on your reply labels. Could both situations allow the same partial reply?")
    notes.append("Check whether a plausible failure of the leading choice was left out.")
    return " ".join(notes)
