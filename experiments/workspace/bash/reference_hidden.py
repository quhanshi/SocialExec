"""Seat-local source audit and explicit information exchange for HiddenBench."""
from collections import Counter, defaultdict
import re
import unicodedata

METHOD = (
    "Check for distributed evidence. Your list may differ from a peer's; fact numbers can be local "
    "and reordered. 'Not in my list' is not a contradiction. Repeated votes do not add sources. "
    "For each peer, inspect the sentence introducing the most new content words beyond your sheet "
    "and earlier public messages. Check the original context, especially negations and updates. "
    "Attribute claims to speakers; a novel claim may be wrong. Reconsider all options."
)
IGNORE = set(("i me my you your he she they them us his our it we this that these those is am have was are "
              "has been had does do did be not its in for the a an but no and or by of to there with from "
              "at as after before so if than when where what which who why how would can should on my "
              "first second person option fact facts evidence vote choose keep support choice only will "
              "still maintain remain stay agree given supplied provided switch shifting based confirmed "
              "clearly explicitly claim claims").split())
CITE = re.compile(r"\bfact\s*#?\s*(\d+)\b",re.I)


def tokens(text):
    return set(re.findall(r"[a-z0-9]+",text.casefold()))-IGNORE


def analyze(facts, events, seat):
    seen = tokens(" ".join(facts))
    speakers, citations = defaultdict(list), defaultdict(set)
    for e in events:
        who, text = e["speaker"], e["text"]
        if who != seat:
            for n in CITE.findall(text):
                if 0 < int(n) <= len(facts):
                    citations[int(n)].add(who)
            for part in re.split(r"(?<=[.!?])\s+|\n+", text):
                if part.strip():
                    # A score for retrieval only. Never infer truth from word counts.
                    speakers[who].append((len(tokens(part)-seen),e["id"],part.strip()))
        seen.update(tokens(text))
    examples = []
    for who, candidates in speakers.items():
        n,i,s = max(candidates,key=lambda item:item[0])
        examples.append(dict(speaker=who,source=i,novel=n,quote=s))
    return dict(examples=examples,citations=[dict(number=k,people=sorted(v))
                                           for k,v in sorted(citations.items())])


def feedback(table):
    lines = ["Source audit from the visible transcript. Verbatim excerpts; novelty does not verify truth."]
    for c in table["citations"]:
        lines.append(f"Local Fact {c['number']} mentioned by {', '.join(c['people'])}; "
                     "do not substitute your own numbered entry.")
    for row in table["examples"]:
        lines.append(f"{row['speaker']} (message {row['source']}): {row['quote']}")
    return "\n".join(lines)


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC",text).casefold().split())


def request(facts):
    return ("Our personal fact sheets may differ and the numbering may differ too. "
            "Please quote verbatim any fact on your own sheet absent from my list below, "
            "even if it contradicts the current favorite; focus on observations, not votes.\n"
            + "\n".join(f"- {f}" for f in facts))


def disclose(own_facts, public_request):
    public = normalize(public_request)
    additions = [f for f in own_facts if normalize(f) not in public]
    return ("Additional information from my own sheet:\n"+"\n".join(additions)
            if additions else "No additional item on my sheet.")


if __name__ == "__main__":
    import json
    with open("context.json",encoding="utf-8") as src:
        context = json.load(src)
    with open("events.jsonl",encoding="utf-8") as src:
        print(feedback(analyze(context["facts"],[json.loads(line) for line in src],context["seat"])))
