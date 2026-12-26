from __future__ import annotations

import sys

# First homebase import of the process: it stamps the moment Python finished
# booting, which `--startup-trace` measures the rest of the start-up against.
from ..core import startup_trace

startup_trace.mark("python interpreter")


def entrypoint() -> int:
    argv = sys.argv[1:]
    if argv[:1] == ["__complete"]:
        # Runs on every Tab press: skip the parser and the command imports.
        from .completion import run_complete

        rc = run_complete(argv[1:])
        if rc is not None:
            return rc
    # Imported on use: every module the other commands need loads here.
    from .entry import main

    return int(main(argv))


__all__ = ["entrypoint", "startup_trace"]
