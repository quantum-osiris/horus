"""Fallback for the Node Alpha relay helpers when osiris-cli is not importable."""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple


def _can_use_wsl_curl_bridge(url: str) -> bool:
    return False


def _wsl_curl_request(method: str, url: str, timeout: float = 2.0) -> Tuple[int, str]:
    raise RuntimeError("WSL curl bridge unavailable")


def node_alpha_status(timeout: float = 1.8) -> Dict[str, Any]:
    return {"online": False, "reason": "relay helpers unavailable"}


def node_alpha_line(status: Dict[str, Any]) -> str:
    return "Node Alpha: relay helpers unavailable on this worker"


def check_ledger_readiness(timeout: float = 2.5) -> Dict[str, Any]:
    return {"status": "UNAVAILABLE", "chain_valid": None, "details": {}}


def load_pinned_node_identity() -> Optional[Dict[str, Any]]:
    return None


def send_osiris_intent(prompt: str, stream_stdout: bool = False, timeout: float = 20.0) -> Dict[str, Any]:
    return {"ok": False, "error": "ALPHA_RELAY_UNAVAILABLE"}
