"""The tools every System 488 repository uses. See the README, or run `s488 --help`."""
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("s488util")
except PackageNotFoundError:
    __version__ = "0"
