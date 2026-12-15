# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Native GitHub CLI & scoped repository inspection/operations (S2.1)."""

from horus.github_ops.service import (
    GitHubAuthorizationError,
    GitHubOperationError,
    compare_local_vs_remote,
    commit_verified_changes,
    create_engineering_branch,
    create_pull_request,
    get_workflow_run_logs,
    inspect_repo,
    list_branches,
    list_commits,
    list_issues,
    list_pull_requests,
    list_workflow_runs,
    push_branch,
    register_github_tools,
    verify_github_identity,
)

__all__ = [
    "GitHubAuthorizationError",
    "GitHubOperationError",
    "compare_local_vs_remote",
    "commit_verified_changes",
    "create_engineering_branch",
    "create_pull_request",
    "get_workflow_run_logs",
    "inspect_repo",
    "list_branches",
    "list_commits",
    "list_issues",
    "list_pull_requests",
    "list_workflow_runs",
    "push_branch",
    "register_github_tools",
    "verify_github_identity",
]
