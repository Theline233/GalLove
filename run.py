"""Launch from a source checkout; the Windows installation uses the same main."""
from pathlib import Path

from galgame_assistant.__main__ import main


if __name__ == "__main__":
    raise SystemExit(main(Path(__file__).resolve().parent / "data"))
