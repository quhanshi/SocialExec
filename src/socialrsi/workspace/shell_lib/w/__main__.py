"""V4 guest command. Save the model's Python and run it in the same sandbox."""
import os
from pathlib import Path
import re
import sys

path = Path("/work/auto.py")
if len(sys.argv) == 1:
    source = sys.stdin.buffer.read(32769)
    if not source.strip() or len(source) > 32768:
        raise SystemExit("Provide a nonempty program of up to 32 KiB on stdin.")
    # A new submission chooses its own primary, even if copied from a prior switch.
    if source.startswith(b"# w.use="):
        source = source.partition(b"\n")[2]
elif len(sys.argv) == 3 and sys.argv[1] == "use" and re.fullmatch(r"[A-Za-z0-9_-]{1,16}", sys.argv[2]):
    source = path.read_bytes()
    if source.startswith(b"# w.use="):
        source = source.partition(b"\n")[2]
    source = f"# w.use={sys.argv[2]}\n".encode() + source
else:
    raise SystemExit("Use python -m w < script.py or python -m w use NAME")
compile(source, str(path), "exec")
path.write_bytes(source)
os.execv(sys.executable, [sys.executable, str(path)])
