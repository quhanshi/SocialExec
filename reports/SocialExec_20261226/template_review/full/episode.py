"""A small offline host for trusted fixtures. Do not import untrusted submissions here."""
from copy import deepcopy
from dataclasses import dataclass, replace
from itertools import islice
from math import isfinite

from ..interaction import Choice, Forecast, Request, SeatLog
from ..parts import affected, estimate, expected


@dataclass(frozen=True)
class Question:
    field: str
    actor: str
    window: str
    labels: tuple = ()           # empty for an observed numeric value
    conditional: bool = False    # tied to the applied action


@dataclass(frozen=True)
class Plan:
    name: str
    goal: str
    target: object
    basis: str
    trigger: str
    cancel: str
    options: tuple
    until: int                   # inclusive future decision number of this seat


@dataclass(frozen=True)
class Context:
    key: str
    step: int
    view: object
    space: object
    history: tuple
    memory: object


@dataclass(frozen=True)
class _Input:
    request: Request
    opening: object
    step: int
    history: tuple
    samples: dict
    plan: Plan | None
    actions: tuple | None


def _valid_forecast(question, dist):
    if question.labels:
        if not isinstance(dist, dict) or set(dist) != set(question.labels):
            raise ValueError("forecast must cover exactly the declared outcomes")
        if any(type(p) not in (int, float) for p in dist.values()):
            raise ValueError("non-numeric probability")
        expected(None, None, dist, lambda *_: 0)  # validates finite mass summing to one
    elif type(dist) not in (int, float) or not isfinite(dist):
        raise ValueError("expected a finite numeric prediction")


def _check_plan(program, c, plan):
    if plan is None:
        return None
    def check(predicate):
        value = deepcopy(program).condition(deepcopy(c), predicate, deepcopy(plan.target))
        if value is not None and type(value) is not bool:
            raise ValueError("conditions must return True, False or None")
        return value

    remaining = plan.until - c.step + 1
    if remaining < 1:
        return dict(plan=plan, status="expired", remaining=0)
    trigger, cancel = check(plan.trigger), check(plan.cancel)
    if cancel is True:
        status = "invalidated"
    elif cancel is None or trigger is None:
        status = "unknown"
    else:
        status = "due" if trigger else "waiting"
    return dict(plan=plan, status=status, remaining=remaining, trigger=trigger, cancel=cancel)


def _context(program, data):
    memory = program.seed(deepcopy(data.opening))
    for item in data.history:
        if item[0] == "event":
            _, event, visible, _ = item
            memory = program.update(memory, event, deepcopy(visible))
    req = data.request
    return Context(req.key, data.step, req.view, req.space, data.history, memory)


def _forecast(program, c, question, action, samples):
    q = question
    given = action if q.conditional else None
    dist = program.predict(deepcopy(c), q.field, deepcopy(given))
    n = None
    if dist is None and q.labels:
        def group(view, own):
            return program.group_key(q.field, view, own if q.conditional else None)
        dist, n = estimate(samples, c.view, given, group)
        if dist is not None:
            dist = {label: dist.get(label, 0.0) for label in q.labels}
    if dist is None:
        return None, n
    _valid_forecast(q, dist)
    return Forecast(q.field, deepcopy(dist), deepcopy(given) if q.conditional else ...), n


def _evaluate(cls, frozen, questions, limit):
    """No environment, evaluator, current receipt or post-cutoff history is in scope."""
    data = deepcopy(frozen)
    program = cls()
    c = _context(program, data)
    check = _check_plan(program, c, data.plan)
    actions = data.actions
    if actions is None:
        proposed = deepcopy(program).propose(deepcopy(c), limit)
        actions = tuple(islice(proposed if proposed is not None else (), limit))
    if len(actions) > limit or any(a in actions[:i] for i, a in enumerate(actions)):
        raise ValueError("too many or duplicate candidates")
    objects = deepcopy(program).objects(deepcopy(c))
    forecasts, shared, rows = [], {}, []
    for q in questions:
        if not q.conditional:
            f, n = _forecast(deepcopy(program), c, q, None, data.samples[q.field])
            shared[q.field] = (f, n)
            if f is not None:
                forecasts.append(f)
    for action in actions:
        local = deepcopy(program)
        row = dict(action=action, predictions={}, values={}, counts={})
        if objects is not None:
            hits, unknown = affected(objects, action, local.matches)
            row.update(hits=hits, unknown=unknown)
        for q in questions:
            if q.conditional:
                f, n = _forecast(deepcopy(local), c, q, action, data.samples[q.field])
                if f is not None:
                    forecasts.append(f)
            else:
                f, n = shared[q.field]
            row["predictions"][q.field] = f.estimate if f else None
            row["counts"][q.field] = n
            if f and q.labels:
                row["values"][q.field] = expected(c, action, f.estimate,
                    lambda ctx, move, outcome: local.value(ctx, q.field, move, outcome))
        rows.append(row)
    suggestion = program.suggest(deepcopy(c), deepcopy(rows))
    if suggestion is not None and suggestion not in actions:
        raise ValueError("suggestion must be among the displayed actions")
    return dict(rows=rows, forecasts=tuple(forecasts), check=check, suggestion=suggestion)


def _loss(q, prediction, outcome):
    if not q.labels:
        return (prediction - outcome) ** 2
    if len(q.labels) == 2:
        positive = q.labels[1]
        return (prediction[positive] - int(outcome == positive)) ** 2
    return sum((prediction[label] - int(outcome == label)) ** 2 for label in q.labels)


class Episode:
    """A new instance for each episode and seat. The real actor alone calls submit."""

    def __init__(self, initial, questions=(), *, opening=..., limit=12, legal=None):
        self.questions = tuple(questions)
        self.by_field = {q.field: q for q in self.questions}
        if len(self.questions) != len(self.by_field) or type(limit) is not int or limit < 1:
            raise ValueError("duplicate question or invalid candidate budget")
        for q in self.questions:
            if not q.field or not q.window or not q.actor or len(q.labels) != len(set(q.labels)):
                raise ValueError("incomplete question")
        self.limit, self.legal = limit, legal
        self._opening = deepcopy(opening)
        self.log, self._draft, self._plan = SeatLog(), None, None
        self._frames, self._records, self._receipts = {}, {}, {}
        self._plan_names = set()
        self.versions, self.active, self.changes = {}, None, []
        self.test_version("initial", initial)
        self.activate("initial")

    def preview(self, request, actions=None, *, direct=False):
        """Build a read-only report. A second preview replaces only the unsent draft."""
        self._draft = None
        self.log._open()
        if request.key in self._frames:
            raise ValueError("decision already committed")
        first = next(iter(self._frames.values()), None)
        opening = first.opening if first else self._opening
        if opening is ...:
            opening = request.view
        history = self.log.history()
        samples = {q.field: self.log.samples(q.field) for q in self.questions}
        offered = None if actions is None else tuple(islice(actions, self.limit + 1))
        frame = deepcopy(_Input(request, opening, len(self._frames) + 1, history, samples, self._plan, offered))
        version = None if direct else self.active
        if direct:
            result = dict(rows=[], forecasts=(), check=None, suggestion=None)
        else:
            result = _evaluate(self.versions[version], frame, self.questions, self.limit)
        result.update(key=request.key, step=frame.step, version=version, active_plan=deepcopy(frame.plan))
        self._draft = (frame, result)
        return deepcopy(result)

    def submit(self, key, action, *, plan=..., note="", forecasts=None):
        """Explicit model decision. plan omitted keeps it, None retires it, Plan replaces it."""
        if self._draft is None or self._draft[0].request.key != key:
            raise ValueError("missing or stale preview")
        frame, report = self._draft
        if len(self.log.history()) != len(frame.history):
            raise ValueError("visible state changed")
        if self.legal and not self.legal(deepcopy(frame.request), deepcopy(action)):
            raise ValueError("illegal action")
        old = frame.plan
        current = old if old and old.until > frame.step else None
        if plan is not ...:
            current = deepcopy(plan)
            if current is not None:
                if not isinstance(current, Plan) or not all((current.name, current.goal, current.basis,
                        current.trigger, current.cancel, current.options)) or current.target is None:
                    raise ValueError("incomplete commitment")
                if current.name in self._plan_names or type(current.until) is not int or current.until <= frame.step:
                    raise ValueError("plan needs a fresh name and a future deadline")
        predictions = report["forecasts"] if forecasts is None else tuple(forecasts)
        for i, f in enumerate(predictions):
            q = self.by_field.get(f.field)
            if not q or q.conditional != (f.given is not ...):
                raise ValueError("inconsistent forecast scope")
            if any(g.field == f.field and g.given == f.given for g in predictions[:i]):
                raise ValueError("duplicate prediction")
            _valid_forecast(q, f.estimate)
        change = dict(previous=old, next=current, explicit=plan is not ..., note=note)
        choice = Choice(action, predictions, change, report["version"] or "direct")
        self.log.record(frame.request, choice)
        self._frames[key] = frame
        self._records[key] = deepcopy((report, choice, "program" if forecasts is None else "model"))
        self._draft, self._plan = None, current
        if current is not None:
            self._plan_names.add(current.name)
        return deepcopy(action)

    def receipt(self, key, applied, *, accepted=True):
        self.log.receipt(key, applied, accepted=accepted)
        self._receipts[key] = (accepted, deepcopy(applied))

    def observe(self, event_id, visible, answers=None):
        for (_, field), value in (answers or {}).items():
            q = self.by_field.get(field)
            if q is None or (q.labels and value not in q.labels):
                raise ValueError("undeclared observation")
            if not q.labels and (type(value) not in (int, float) or not isfinite(value)):
                raise ValueError("invalid numeric observation")
        self.log.observe(event_id, visible, answers)

    def audit(self, key):
        """Separate advice, approval, execution, estimated effects and actual evidence."""
        report, choice, source = self._records[key]
        accepted, applied = self._receipts.get(key, (None, None))
        plan = report["active_plan"]
        scores = []
        for i, f in enumerate(choice.forecasts):
            status, value, evidence = self.log.result(key, i)
            loss = _loss(self.by_field[f.field], f.estimate, value) if status == "observed" else None
            scores.append(dict(forecast=f, status=status, observed=value, evidence=evidence, loss=loss))
        return deepcopy(dict(version=choice.version, advice=report["suggestion"], choice=choice.action,
            accepted=accepted, applied=applied, check=report["check"], plan_change=choice.plan,
            chosen_option=choice.action in plan.options if plan else None,
            applied_option=applied in plan.options if plan and accepted else None,
            forecast_source=source, scores=scores))

    def test_version(self, name, cls):
        """A tested version can be selected later. Neither test nor replay activates it."""
        if not name or name == "direct" or name in self.versions:
            raise ValueError("choose a fresh version ID")
        cls().selftest()
        for key, frame in self._frames.items():
            report, _, _ = self._records[key]
            if frame.actions is None:
                # Validate the new generator as well as comparing on the logged menu.
                _evaluate(cls, frame, self.questions, self.limit)
            fixed = replace(frame, actions=tuple(r["action"] for r in report["rows"]))
            _evaluate(cls, fixed, self.questions, self.limit)
        self.versions[name] = cls
        self.changes.append(("tested", name, len(self._frames)))

    def activate(self, name):
        if name not in self.versions:
            raise ValueError("version has not passed testing")
        self.active, self._draft = name, None
        self.changes.append(("activated", name, len(self._frames)))

    def compare(self, left, right, field):
        """Evaluate two rules on the SAME old candidate sets and visible prefixes."""
        q = self.by_field[field]
        actual = {r.before.key: r for r in self.log.samples(field)}
        paired, coverage = [], [0, 0]
        for key, frame in self._frames.items():
            if key not in actual:
                continue
            sample = actual[key]
            old_rows = self._records[key][0]["rows"]
            fixed = replace(frame, actions=tuple(row["action"] for row in old_rows))
            pair = []
            for i, name in enumerate((left, right)):
                report = _evaluate(self.versions[name], fixed, self.questions, self.limit)
                prediction = next((f for f in report["forecasts"] if f.field == field
                                   and (f.given is ... or f.given == sample.action)), None)
                if prediction is not None:
                    coverage[i] += 1
                    pair.append(_loss(q, prediction.estimate, sample.value))
            if len(pair) == 2:
                paired.append(pair)
        return dict(eligible=len(actual), coverage=coverage, paired=len(paired),
                    mean_loss=[sum(xs) / len(xs) for xs in zip(*paired)] if paired else [None, None])
