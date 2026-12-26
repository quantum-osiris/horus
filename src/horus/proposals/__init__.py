# SPDX-License-Identifier: Apache-2.0
"""Paste-to-proposal workflow: untrusted intake, local refinement, durable review and one-time approval.

Nothing in this package runs a proposed action before a valid operator gesture on the displayed
revision. Before approval it only reads the operator's input, calls the local model and writes
private bookkeeping under HORUS_HOME/proposals.
"""

from horus.proposals.intake import Intake, build_intake, wants_proposal
from horus.proposals.store import ProposalStore

__all__ = ["Intake", "ProposalStore", "build_intake", "wants_proposal"]
