"""Guest boundary for model-authored Hanabi rules, including shadow and pytest runs."""
from hanabi_faces import native_move, to_faces
from native_edit import check, evaluate as run_rule


def evaluate(source, x):
    answer = run_rule(source, to_faces(x))
    if type(answer) is dict and "move" in answer:
        answer = {**answer, "move": native_move(answer["move"])}
    return answer
