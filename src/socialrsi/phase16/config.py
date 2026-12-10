"""Phase 16 arms and discoverability treatments."""
from dataclasses import dataclass

from socialrsi.phase14.config import Phase14ArmSpec, PREBUILT_TOOL_NAMES, load_skill_for_family

FILES = ("workspace_list", "workspace_read", "workspace_write")
LIBRARY_ROOT = "/opt/socialexec/library"
IMPORT_EXAMPLE = (
    "import sys; sys.path.insert(0, '/opt/socialexec/library'); "
    "from socialexec_library.session import Session; s=Session()"
)
RAW_QUICKSTART = (
    IMPORT_EXAMPLE + "\n"
    "Read library docs via run_python, not workspace_read: print(open('/opt/socialexec/library/README.md').read()). "
    "Use print(s.state_query()) for visible message IDs. "
    "Examples on s: state_update(updates=[dict(op='add',kind='offer',actor='Partner',subject='meeting',key='slot',value='15:00',source_msg_id='M0001')]); "
    "solve_options(mode='integer_split',params={'items':{'A':3},'self_values':{'A':5},'partner_values':{'A':2}}); "
    "solve_options(mode='options',params={'issues':{'slot':{'AM':[10,8],'PM':[4,12]}}}); "
    "solve_options(mode='schedule',params={'start_place':'Hub','start_time':'09:00','travel_minutes':{'Hub':{'P':10}},"
    "'tasks':[{'name':'T','place':'P','window':['09:00','10:00'],'duration_min':20,'required':True}]}); "
    "check_draft(draft_message='Please confirm.',planned_action='ask'); "
    "simulate_branches(actions=[{'name':'ask','kind':'ask_and_wait'}],hypotheses=[{'hypothesis_id':'H1','partner_reaction':'counter'}]). "
    "Use print(s.method(...)) to see the result. Examples are synthetic, not task facts. "
    "Reuse existing components when useful; write new code only for unmet needs. No tool use is mandatory."
)
EASY_QUICKSTART = (
    "Ready-to-use Python library. No path setup or installation needed. "
    "Use run_python(code=\"from socialexec import Session; s=Session(); s.state().show()\") "
    "to inspect entries and visible message IDs. Use one Session per execution. "
    "workspace_read(path='@library/QUICKSTART.md') reads copy-ready examples. "
    "run_python(script_path='@library/examples/inspect_state.py') directly inspects current visible state. "
    "Common methods on s: record(kind='offer',actor='Partner',subject='meeting',key='slot',value='15:00',source='M0001'); "
    "solve_allocation(items={'A':3},self_values={'A':5},partner_values={'A':2}); "
    "solve_choices(issues={'slot':{'AM':[10,8],'PM':[4,12]}}); "
    "solve_schedule(start_place='Hub',start_time='09:00',travel_minutes={'Hub':{'P':10}},"
    "tasks=[{'name':'T','place':'P','window':['09:00','10:00'],'duration_min':20,'required':True}]); "
    "review('Please confirm.',planned_action='ask'); "
    "compare(actions=[{'name':'ask','kind':'ask_and_wait'}],hypotheses=[{'hypothesis_id':'H1','partner_reaction':'counter'}]). "
    "Each convenience method returns a dict-like result: append .show() for concise output; index for full fields. "
    "Examples are synthetic, not task facts. Keep unknown values unknown; never invent message IDs. "
    "Reuse existing components when useful; write new code only for unmet needs. No tool use is mandatory."
)
WORKSPACE_GUIDE = (
    "When useful, maintain changing facts, commitments, open questions and plans in your private workspace. "
    "Inspect and update earlier work rather than recreating it. Do not write files just to satisfy a quota."
)
GUIDES = {
    "none": "",
    "inventory": "Read-only files: README.md, guide.md, socialexec_library/session.py.",
    "guide": WORKSPACE_GUIDE,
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
    dynamic_inventory: bool = False
    easy_library: bool = False
    quickstart: bool = False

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
        if self.easy_library:
            note.append(EASY_QUICKSTART)
        elif self.library:
            note.append(f"Read-only preset Python capabilities are available at {LIBRARY_ROOT}. See README.md.")
            if self.quickstart:
                note.append(RAW_QUICKSTART)
        if self.guidance != "none":
            note.append(GUIDES[self.guidance])
        if self.dynamic_inventory:
            note.append("Each social turn lists your own saved file metadata; inspect contents only when useful.")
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
        # Keep the original B1 static library inventory distinct from private file discoverability.
        Condition("B8_dynamic_inventory", python=True, library=True, dynamic_inventory=True),
        Condition("B9_combined_inventory", python=True, library=True, guidance="combined", dynamic_inventory=True),
        Condition("A9_empty_guided", python=True, guidance="guide"),
        Condition("A10_empty_inventory", python=True, dynamic_inventory=True),
        Condition("A11_empty_guided_inventory", python=True, guidance="guide", dynamic_inventory=True),
        Condition("A12_notes_guided", guidance="guide"),
        Condition("C3_empty_round_local", python=True, persist=False),
        Condition("A13_library_quickstart", python=True, library=True, quickstart=True),
        Condition("A14_easy_library", python=True, library=True, easy_library=True),
        Condition("A15_easy_guided", python=True, library=True, easy_library=True,
                  guidance="guide", dynamic_inventory=True),
    )
}
