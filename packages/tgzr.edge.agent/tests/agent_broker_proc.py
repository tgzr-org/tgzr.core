"""A process asking the token broker for a token (the cross-process refresh test).

Usage: python agent_broker_proc.py <locks dir> <token store file> <org url> <go file>
Waits for <go file>, then prints the access token it got.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from agent_fakes import FileTokenStore  # this script's folder is on sys.path
from tgzr.edge.agent import TokenBroker


def main() -> None:
    locks, store, org, go = sys.argv[1:5]
    broker = TokenBroker(Path(locks), store=FileTokenStore(Path(store)))
    print("ready", flush=True)
    deadline = time.monotonic() + 30
    while not Path(go).exists() and time.monotonic() < deadline:
        time.sleep(0.005)
    print(broker.access_token(org), flush=True)


if __name__ == "__main__":
    main()
