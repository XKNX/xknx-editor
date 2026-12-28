"""The editor's startup arguments, shared by all user interfaces."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Start:
    """The command line as the editor takes it."""

    argv: list[str]  # The program and the arguments understood, as in sys.argv.
    messages: list[str]  # What was not understood, to be told to the user.
    left_out: list[str]  # Arguments after options that are no project to open.
