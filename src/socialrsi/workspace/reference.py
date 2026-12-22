"""Build a stable public reference from a host-owned Markdown file."""
from functools import cache
from pathlib import Path


SOURCE = Path(__file__).with_name("shell_lib") / "reference.md"
EXAMPLES = SOURCE.with_name("comparisons.md")


@cache
def _example(benchmark: str) -> str:
    intro, *blocks = EXAMPLES.read_text(encoding="utf-8").strip().split("\n## ")
    sections = dict(block.split("\n", 1) for block in blocks)
    if len(blocks) != 2 or set(sections) != {"CT", "RHS"}:
        raise ValueError("Unexpected runnable comparison sections")
    return intro.rstrip() + "\n\n" + sections[benchmark.upper()].strip()


@cache
def render(benchmark: str, *, domain: bool, revision: int = 13) -> str:
    """Select only the interfaces exposed to this arm. No prompt or seat content is interpolated."""
    if revision not in (13, 14, 15) or (benchmark not in ("ct", "rhs")
                                        and not (revision == 15 and benchmark == "hanabi")):
        raise ValueError("Unsupported workspace reference")
    common, *blocks = SOURCE.read_text(encoding="utf-8").strip().split("\n## ")
    sections = {block.split("\n", 1)[0]: "## " + block.strip() for block in blocks}
    if len(blocks) != 4 or set(sections) != {"CT", "RHS", "CT domain", "RHS domain"}:
        raise ValueError("Unexpected workspace reference sections")
    name = benchmark.upper()
    if revision == 15:
        sections["HANABI"] = (
            "## Hanabi\n\nChoose from w.c['legal_moves']. Use PLAY, DISCARD, REVEAL_COLOR, REVEAL_RANK "
            "for partner replies. Your own hidden cards are unavailable. "
            "w.c has own_card_knowledge, partner_hand, partner_card_knowledge, rank_copies, fireworks, "
            "discard_pile, deck_size, information_tokens and life_tokens. "
            "Forecast f(view) returns a partner reply type."
        )
        sections["HANABI domain"] = (
            "## Hanabi domain\n\nCall domain as a separate tool. Check its schema for available queries. "
            "Card probabilities assume uniform draws subject to direct clues. Estimate intent yourself."
        )
        common += ("\nIf a response could change your decision, test a contrasting action under a plausible "
                   "different assumption. Use the latest public moves when reusing a check. "
                   "Keep, revise or pause the check in light of revealed feedback.")
    if revision == 14:
        start = common.index("Save and run a comparison (template)")
        end = common.index("Call w.branches once", start)
        common = common[:start] + _example(benchmark) + "\n\n" + common[end:]
    parts = [common.rstrip(), sections[name]]
    if domain:
        parts.append(sections[name + " domain"])
    return "\n\n".join(parts)
