"""Top-level launcher entrypoint for PyInstaller standalone VoicePCControl.exe."""

import sys

from agent.main import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
