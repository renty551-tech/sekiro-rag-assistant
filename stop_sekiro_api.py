from __future__ import annotations

import os
import signal
from pathlib import Path

from sekiro_ai.config import ROOT


PID_FILE = ROOT / "data" / "sekiro_api.pid"


def main() -> None:
    if not PID_FILE.exists():
        print("No API PID file found.")
        return
    process_id = int(PID_FILE.read_text(encoding="ascii").strip())
    try:
        os.kill(process_id, signal.SIGTERM)
        print(f"Stopped Sekiro API process {process_id}.")
    except ProcessLookupError:
        print(f"Process {process_id} is no longer running.")
    PID_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
