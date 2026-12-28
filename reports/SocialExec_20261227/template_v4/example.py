"""Offline demonstration with trusted code. Never import or execute model replies here."""
import inspect
import textwrap
from types import SimpleNamespace

if __package__=="template_v4":
    from template_review.full.episode import Question, Request
    from template_review.modular.engine import Episode
    from template_review.modular.example import Trade
else:
    from reports.SocialExec_20261226.template_review.full.episode import Question, Request
    from reports.SocialExec_20261226.template_review.modular.engine import Episode
    from reports.SocialExec_20261226.template_review.modular.example import Trade
from .workflow import Contract


def choose(c, offers):
    """Complete draft. Maximize expected share and keep the first offer on a tie."""
    def gain(x):
        yes = x/10 + c.memory.get((x,"yes"),0)
        no = (10-x)/10 + c.memory.get((x,"no"),0)
        return yes/(yes+no)*(10-x)
    return max(offers,key=gain)


def prompts():
    # The task supplies the vocabulary and legal action range. No example tells the model what to pick.
    contract = Contract(
        task='Offer an integer in [1,9] out of a pot of 10. An accepted offer leaves the remainder. '
             'A refusal pays zero. Outcomes are "yes" and "no". Return {"variants":["..."]} '
             'containing top-level method definitions, or {"variants":[]} if incompatible.',
        value='def value(self,c,field,action,outcome): Return payoff conditional on that outcome.',
        choice='def suggest(self,c,rows): Each row has action and rank (1 is best). Choose one offer.')
    policy = inspect.getsource(choose)
    weight = textwrap.dedent(inspect.getsource(Trade.weight))
    translation = contract.translate(policy,weight)
    # Here the human-written Trade class stands in for an approved translation.
    fixtures = [dict(offer=x,reply=y,utility=Trade().value(None,"accept",x,y))
                for x in (3,5) for y in ("yes","no")]
    review = contract.review(policy,inspect.getsource(Trade),fixtures)
    return translation, review


def check():
    question = Question("accept","partner","reply",("yes","no"),conditional=True)
    controller = Episode(Trade,[question],rank_by="accept")
    memory, offers, matches = {}, [3,5], []
    for i in (1,2):
        token = f"offer-{i}"
        view = SimpleNamespace(memory=memory)
        expected = choose(view,offers)
        observed = controller.preview(Request(token,{},offers),offers)["suggestion"]
        if expected!=observed:
            raise ValueError("Translation disagrees with the draft")
        matches.append((expected,observed))
        if i==1:
            action = controller.submit(token,observed)
            controller.receipt(token,action)
            controller.observe("reply-1",{"offer":action,"reply":"no"},{(token,"accept"):"no"})
            memory[(action,"no")]=1
    return matches


if __name__=="__main__":
    for pair in check():
        print("Whole policy / template",*pair)
    print("Prepared offline:",len(prompts()),"prompts. No model calls.")
