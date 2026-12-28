"""Optional evidence from the model's own rules. No environment or payoff oracle."""
import ast
from textwrap import dedent, indent

from socialrsi.workspace.policy_file import decode, FileError
from .native import decision, dump, prompt
from .expectation import compare_values
from .policy import validate

PROMPT = ("When considering a different action, compare it with the program's proposal. Check the "
          "consequences you can compute, what each option requires from others, and the cost if they "
          "respond differently. Identify what would make the alternative better and whether visible "
          "evidence supports that assumption. The program can be wrong. Keep the final decision yours.")

TOOLS = (' You may use {"tool":"CompareActions","actions":[<exact legal action>,<exact legal action>]} '
         'to apply the current file to up to three actions on the same observation. Treat calculations '
         'as fallible program outputs. An estimate of a response is not an observed outcome.')

AUTHOR = """Extend the supplied policy with ONE Python method evaluate_action(self, c, move). Use only the public task, schema, visible inputs and existing methods. Reuse the same computations as the policy to evaluate any legal action, including actions outside its preferred candidates. Do not select a move or modify any policy method. Apply the same function independently to each decision option. A single item is a legal native move.
Return a small JSON-serializable dict with exactly these keys:
facts: compact computed consequences and relevant quantities verifiable from visible information.
outcomes: a list of distinct immediate or conditional outcomes. For each, give condition, gain (numeric change from the task's stated baseline in objective units before action costs, or null when unknown), and cost (separate known costs, or null). Put the stated forecast event first when applicable, otherwise the known immediate consequence first. Do not conflate a failed prediction with a terminal outcome. Leave uncertain future values unknown.
assumptions: brief limitations of forecasts or value calculations. Label proxy estimates clearly. The framework separately computes the policy forecast so do not repeat the forecast or recommend the winning action.
Keep this description compact in English, at most 1600 bytes per result. No hidden state, case-specific constants, fits to the example, imports, decorators, printing or external access. Only use methods on the provided policy, Python builtins, math, Counter or deepcopy. Return a single JSON object {"method":"def evaluate_action(self, c, move):..."}."""


VALUE_GUIDE = ("Your program supplies conditional branches from visible information. Each p is unconditional "
               "given this action. Return on a branch is gain - cost + continuation, measured from the same "
               "point for all actions. Continuation is later net return. Probabilities and later values can "
               "be speculative. Ranges are bounds and null means unknown. Check the assumptions, including "
               "whether a lost opportunity could actually be recovered. Keep the final choice yours.")

SCENARIO_GUIDE = (' To check different assumptions without changing your policy, you may include "scenarios" '
                  'in CompareActions, one object per action in order. Each has "assumptions" and "branches", '
                  'a list of mutually exclusive exhaustive objects with condition, p, gain, cost, terminal '
                  '(boolean), continuation (zero for terminal). Use only visible evidence. Probabilities '
                  'sum to one. Use [low,high] or null for uncertain numbers. This leaves forecast unchanged.')

VALUE_LEGEND = ("Indices start at 0. Values follow action order. Delta is action minus reference. "
                "At p_at_tie the two actions tie. Vary only the indicated branch probability, "
                "offsetting the change in balancing_branch. All other probabilities and payoffs stay "
                "fixed. The indicated action is better below that threshold. These are hypothetical "
                "crossings, not probability estimates. For an unknown net branch return, net_at_tie is "
                "the value needed to tie, higher is better. Bounds use feasible probability mass totaling one.")


def extend(files,raw,*,method_name="evaluate_action"):
    """Accept only an appended evaluator. Preserve every original byte and test."""
    value = decode(raw)
    if not isinstance(value,dict) or set(value)!={"method"} or type(value["method"]) is not str:
        raise FileError("Provide one method as a string.")
    method = indent(dedent(value["method"].strip("\n")), "    ")
    body = ast.parse("class Extra:\n"+method).body
    if len(body)!=1 or len(body[0].body)!=1:
        raise FileError("Only one method may be added.")
    f = body[0].body[0]
    if (method_name not in ("evaluate_action","value_branches") or not isinstance(f,ast.FunctionDef) or f.name!=method_name or
            [a.arg for a in f.args.args]!=["self","c","move"] or f.args.defaults or f.args.kwonlyargs
            or f.args.vararg or f.args.kwarg or f.args.posonlyargs or f.returns or f.decorator_list
            or any(a.annotation for a in f.args.args)):
        raise FileError(f"Expected def {method_name}(self, c, move).")
    new = {**files,"rules.py":files["rules.py"]+"\n"+method+"\n"}
    validate(new)
    return new


def _facts(program,initial,obs,move):
    report = program.evaluate_action(initial,obs,move)
    if (not isinstance(report,dict) or set(report)!={"facts","outcomes","assumptions"}
            or not isinstance(report["outcomes"],list) or not report["outcomes"]
            or len(dump(report).encode())>1600):
        raise FileError("Invalid or oversized action assessment.")
    for outcome in report["outcomes"]:
        if (not isinstance(outcome,dict) or not all(k in outcome for k in ("condition","gain","cost"))
                or not isinstance(outcome["condition"],str) or not outcome["condition"].strip()):
            raise FileError("Missing comparison outcome fields.")
        if any(outcome[k] is not None and type(outcome[k]) not in (float,int) for k in ("gain","cost")):
            raise FileError("Use numeric or null gain and cost.")
    return report


def compare(program, initial, obs, actions, *, mode="compare_actions", scenarios=None):
    if mode not in ("compare_actions","branches","expected_value"):
        raise FileError("Unknown comparison mode.")
    if type(actions) is not list or not 1<=len(actions)<=3:
        raise FileError("Provide one to three legal actions.")
    if any(not decision.legal(program.game, obs["state"], a) or a in actions[:i] for i,a in enumerate(actions)):
        raise FileError("Use distinct legal native actions.")
    if scenarios is not None and (mode=="compare_actions" or type(scenarios) is not list or len(scenarios)!=len(actions)):
        raise FileError("Optional scenarios require value mode and one report per action in order.")
    rows = []
    for move in actions:
        report = _facts(program,initial,obs,move) if mode=="compare_actions" or program.has_evaluator else {}
        row = dict(move=move,forecast=program.forecast(initial,obs,move),**report)
        if mode!="compare_actions":
            estimate = program.value_branches(initial,obs,move) if scenarios is None else scenarios[len(rows)]
            if (not isinstance(estimate,dict) or set(estimate)!={"branches","assumptions"}
                    or not isinstance(estimate["branches"],list) or len(estimate["branches"])>6
                    or not isinstance(estimate["assumptions"],(str,list)) or len(dump(estimate).encode())>2400):
                raise FileError("Provide up to six branches and compact assumptions.")
            row.update(branches=estimate["branches"],branch_assumptions=estimate["assumptions"])
        rows.append(row)
    result = dict(tool="CompareActions",version=program.version,conditional_on_move=program.after_move,
                  evidence="Computed by your own program from this observation. Forecasts and calculations can be wrong.",
                  actions=rows)
    if mode!="compare_actions":
        if scenarios is not None:
            result["branch_source"]="One-time model assumptions. Policy and forecast unchanged."
        values = compare_values([r["branches"] for r in rows])
        if mode=="expected_value":
            result["valuation"] = dict(legend=VALUE_LEGEND,**values)
    prompt.public_only(result)
    return result
