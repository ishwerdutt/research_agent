import sys
from pathlib import Path
import uuid

from langgraph.types import Command

# Allow running directly as `python athena/src/athena/cli.py`
_SRC_DIR = Path(__file__).resolve().parents[1]
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from athena.graph import learning_graph  # noqa: E402


def run_cli() -> None:
    """Interactive CLI for Athena Phase 1 Core Learning Graph."""
    thread_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}

    print("Athena Phase 1 — Core Learning CLI (type 'skip' during questions to advance)\n")
    user_input = input("What would you like to learn or ask? ").strip()
    if not user_input:
        return

    printed_count = 0
    result = learning_graph.invoke({"user_input": user_input}, config=config)

    while True:
        messages = result.get("messages", [])
        for msg in messages[printed_count:]:
            if msg.type == "ai":
                print(f"\nAthena:\n{msg.content}\n")
        printed_count = len(messages)

        interrupts = result.get("__interrupt__")
        if not interrupts:
            break

        answer = input("Your answer (or 'skip'): ").strip()
        result = learning_graph.invoke(Command(resume=answer), config=config)


if __name__ == "__main__":
    run_cli()
