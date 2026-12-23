import os
from pathlib import Path

def _env_flag(name: str, default: bool = False) -> bool:
    """Read a boolean flag from the environment."""
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


DEBUG = _env_flag("AGENTL_DEBUG", False)

# In debug mode, state is kept inside the repository working directory so that
# tests and local experiments never touch the user's real home directory.
ROOT_DIR = Path.cwd().joinpath("tests", ".agentl") if DEBUG else Path.home().joinpath(".agentl")
