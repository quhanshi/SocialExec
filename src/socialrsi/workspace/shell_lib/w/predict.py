"""Guest helper. Appended to the v2 session only."""
__all__.append("predict")


def predict(value):
    """Register one forecast of the next other player's action from auto.py."""
    import __main__
    from hashlib import sha256
    from pathlib import Path

    source = Path(getattr(__main__, "__file__", "")).resolve()
    if source != _work / "auto.py":
        raise ValueError("Call w.predict(value) from /work/auto.py")
    if type(value) not in (str, int):
        raise ValueError("Use an integer or action type")
    event = {"version": sha256(source.read_bytes()).hexdigest(), "value": value, "round": c["round"]}
    (_work / ".socialexec-forecast.json").write_text(json.dumps(event), encoding="utf-8")
