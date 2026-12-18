"""Private, source-linked annotations made by the caller. No language matching."""
from hashlib import sha256
import json
from pathlib import Path


class Evidence:
    def __init__(self, messages, seat, root=None):
        self.path = (root or Path.cwd()) / ".evidence.json"
        # Keep provenance separate from mutable records used in what-if simulations.
        self.sources = {m["id"]: dict(m) for m in messages}
        self.seat = seat

    def _digest(self, event_id):
        data = json.dumps([self.seat, self.sources[event_id]], sort_keys=True)
        return sha256(data.encode()).hexdigest()

    @staticmethod
    def _validate(values):
        if not isinstance(values, dict) or any(
            not name.strip() or (type(value) is not bool and value is not None)
            for name, value in values.items()
        ):
            raise ValueError("Use mark(message_id, condition=True), False or None for unknown")

    def _load(self):
        if not self.path.exists():
            return {}
        rows = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(rows, dict):
            raise ValueError("Invalid .evidence.json")
        for key, row in rows.items():
            event_id = int(key)
            if (key != str(event_id) or event_id not in self.sources or not isinstance(row, dict)
                    or row.get("source") != self._digest(event_id)):
                raise ValueError(f"Source changed at #{key}. Move .evidence.json aside and review again.")
            self._validate(row.get("values"))
        return rows

    def mark(self, event_id, /, **values):
        """Replace a message's judgments. An empty mark means reviewed and irrelevant."""
        if type(event_id) is not int or event_id not in self.sources:
            raise ValueError("Use a visible message id from messages, not an index or action id")
        self._validate(values)
        rows = self._load()
        rows[str(event_id)] = {"source": self._digest(event_id), "values": values}
        self.path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")

    def unreviewed(self):
        """Return visible messages with no annotation yet."""
        rows = self._load()
        return [dict(m) for i, m in self.sources.items() if str(i) not in rows]

    def evidence(self):
        """Latest judgment per condition in event order, with id, speaker and source text."""
        rows = self._load()
        current = {}
        for i, source in self.sources.items():
            if str(i) in rows:
                for name, value in rows[str(i)]["values"].items():
                    current[name] = dict(source, value=value)
        return current

    def confirmed(self, *names):
        """Require complete review and an explicit latest True for each named condition."""
        if not names or any(not isinstance(name, str) or not name.strip() for name in names):
            raise ValueError("Supply one or more condition names")
        if self.unreviewed():
            return False
        current = self.evidence()
        return all(current.get(name, {}).get("value") is True for name in names)
