"""``python -m tgzr.edge.bootstrap qt|rust [arguments]``: what each executable does."""

import sys

from .launcher import DESKTOPS, main

if sys.argv[1:2] and sys.argv[1] in DESKTOPS:
    sys.exit(main(sys.argv[1], argv=sys.argv[2:]))
sys.exit(f"usage: python -m tgzr.edge.bootstrap {'|'.join(DESKTOPS)} [arguments]")
