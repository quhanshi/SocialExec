"""Phase 16 arms and discoverability treatments."""
from dataclasses import dataclass

from socialrsi.phase14.config import Phase14ArmSpec, PREBUILT_TOOL_NAMES, load_skill_for_family

FILES = ("workspace_list", "workspace_read", "workspace_write")
LIBRARY_ROOT = "/opt/socialexec/library"
IMPORT_EXAMPLE = (
    "import sys; sys.path.insert(0, '/opt/socialexec/library'); "
    "from socialexec_library.session import Session; s=Session()"
)
GUIDES = {
    "none": "",
    "inventory": "Read-only files: README.md, guide.md, socialexec_library/session.py.",
    "guide": "Optional guide: track changing facts, commitments and open questions; reuse helpers only when useful.",
    "templates": "You may create your own notes or helpers. Example: a note with source, status and next check; no format is required.",
    "catalog": "Library capabilities: record/query state, solve constraints, check drafts, and compare conditional branches.",
    "examples": IMPORT_EXAMPLE + "; print(s.state_query(kind='commitment')). A program may query, solve, then check a draft.",
    "combined": "",
    "check": "Before submitting, consider whether changed evidence warrants refreshing anything you decided to keep. Writing is optional.",
}
GUIDES["combined"] = "\n".join(GUIDES[g] for g in ("inventory", "guide", "templates", "catalog", "examples"))
GUIDES["check"] = GUIDES["combined"] + "\n" + GUIDES["check"]


@dataclass(frozen=True)
class Condition:
    name: str
    skill: bool = True
    files: bool = True
    python: bool = False
    native: bool = False
    library: bool = False
    guidance: str = "none"
    persist: bool = True

    def spec(self) -> Phase14ArmSpec:
        names = (*FILES,) if self.files else ()
        if self.python:
            names += ("run_python",)
        if self.native:
            names += PREBUILT_TOOL_NAMES
        # No automatic ledger summaries in any arm: never inject an information advantage.
        return Phase14ArmSpec(self.name, self.persist, self.python, self.native, False,
                              (*names, "submit_message"), "")

    def addendum(self, family) -> str:
        prefix = load_skill_for_family(family)[1] if self.skill else ""
        note = ["## Tool & Workspace Permissions",
                "Use submit_message for the only official message. Tools are optional; final-answer prompts are tool-free."]
        if self.files:
            note.append("Private files under /work " +
                        ("are retained this episode." if self.persist else "are reset at each new round."))
        if self.python:
            note.append("run_python executes Python in an offline container. No interpreter state persists between calls.")
        if self.library:
            note.append(f"Read-only preset Python capabilities are available at {LIBRARY_ROOT}. See README.md.")
        if self.guidance != "none":
            note.append(GUIDES[self.guidance])
        return "\n\n".join(([prefix] if prefix else []) + note)


CONDITIONS = {
    c.name: c for c in (
        Condition("A0_bare", skill=False, files=False),
        Condition("A1_skill", files=False),
        Condition("A2_notes"),
        Condition("A3_empty", python=True),
        Condition("A4_native", native=True),
        Condition("A5_library", python=True, library=True),
        Condition("A6_guided", python=True, library=True, guidance="combined"),
        Condition("A7_hybrid", python=True, native=True, library=True),
        # Same arbitrary-code access as A5, without providing the library.
        Condition("A8_native_exec", python=True, native=True),
        *(Condition(f"B{i}_{g}", python=True, library=True, guidance=g) for i, g in enumerate(GUIDES)),
        Condition("C0_round_local", python=True, library=True, persist=False),
        Condition("C1_persistent", python=True, library=True),
    )
}
