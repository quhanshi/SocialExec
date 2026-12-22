"""R18. Price the next decision using the acting seat's visible information only."""


def evidence_for(game, projection, workspace):
    view = projection["parameters"]
    if game == "ct":
        from .concessions import Concessions
        return Concessions(view, projection["public_moves"], projection["context"]["seat"], workspace.offer_data)
    if game == "rhs":
        from .reciprocity import Reciprocity
        return Reciprocity(view)
    if game == "hanabi":
        from .coordination import Coordination
        return Coordination(view, projection["public_moves"])
    raise ValueError("Unsupported domain evidence")
