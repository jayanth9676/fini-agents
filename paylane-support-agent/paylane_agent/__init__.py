import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from .tools import (
    escalate_to_human,
    get_customer,
    get_transaction,
    issue_refund,
    list_customer_transactions,
)

__version__ = "5.0.0"
__all__ = [
    "get_customer",
    "get_transaction",
    "issue_refund",
    "escalate_to_human",
    "list_customer_transactions",
]

# Native Google ADK 2.0 Agent Discovery Entrypoint
def _get_root_agent():
    try:
        from .adk_agent import ADKPaylaneSupportAgent
        return ADKPaylaneSupportAgent().agent
    except Exception:
        return None

root_agent = _get_root_agent()
if root_agent is not None:
    __all__.append("root_agent")

