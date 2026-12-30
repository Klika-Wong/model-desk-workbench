"""Keep macOS temp paths usable without following links inside user projects."""
from pathlib import Path
import sys


def normalize_system_prefix(path: Path) -> Path:
    """Expand only the expected Darwin root alias, then let callers check every component."""
    if sys.platform != "darwin":
        return path
    parts = path.parts
    if len(parts) < 3 or parts[:2] not in (("/", "var"), ("/", "tmp")) or ".." in parts:
        return path
    alias = Path("/", parts[1])
    expected = Path("/private", parts[1])
    try:
        if alias.parent / alias.readlink() == expected:
            return expected.joinpath(*parts[2:])
    except OSError:
        pass
    return path
