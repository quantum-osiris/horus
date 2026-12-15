# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Explicit execution permission management and runtime guard separated from hiring."""

from __future__ import annotations

import sqlite3
import uuid

from horus.db import utc_now_iso
from horus.workforce.models import (
    RESTRICTED_FIXTURE_SCOPES,
    VALID_PERMISSION_SCOPES,
    ExecutionPermission,
)


class PermissionDeniedError(PermissionError):
    """Raised when an agent lacks an active execution permission or violates tier boundaries."""


def _row_to_permission(row: sqlite3.Row) -> ExecutionPermission:
    return ExecutionPermission(
        permission_id=str(row["permission_id"]),
        agent_id=str(row["agent_id"]),
        hire_id=str(row["hire_id"]),
        scope=str(row["scope"]),
        granted_by=str(row["granted_by"]),
        is_active=bool(int(row["is_active"])),
        granted_at=str(row["granted_at"]),
        revoked_at=str(row["revoked_at"]) if row["revoked_at"] is not None else None,
    )


def grant_permission(
    conn: sqlite3.Connection,
    agent_id: str,
    hire_id: str,
    scope: str,
    granted_by: str = "operator",
) -> ExecutionPermission:
    """Explicitly grant an execution permission scope to a hired agent."""
    clean_scope = (scope or "").strip()
    if clean_scope not in VALID_PERMISSION_SCOPES:
        raise ValueError(
            f"Invalid permission scope {scope!r}; must be one of {VALID_PERMISSION_SCOPES}"
        )

    agent_row = conn.execute(
        "SELECT agent_id FROM workforce_agents WHERE agent_id = ?",
        (agent_id,),
    ).fetchone()
    if agent_row is None:
        raise ValueError(f"Unknown workforce agent_id: {agent_id!r}")

    hire_row = conn.execute(
        "SELECT hire_id, agent_id, hire_tier, status FROM workforce_hires WHERE hire_id = ?",
        (hire_id,),
    ).fetchone()
    if hire_row is None:
        raise ValueError(f"Unknown workforce hire_id: {hire_id!r}")
    if str(hire_row["agent_id"]) != agent_id:
        raise ValueError(
            f"Hire {hire_id!r} belongs to agent {hire_row['agent_id']!r}, not {agent_id!r}"
        )
    if str(hire_row["status"]) != "active":
        raise PermissionDeniedError(
            f"Cannot grant permission on non-active hire {hire_id!r} (status={hire_row['status']!r})"
        )

    hire_tier = str(hire_row["hire_tier"])
    if hire_tier == "fixture_sandbox_only" and clean_scope in RESTRICTED_FIXTURE_SCOPES:
        raise PermissionDeniedError(
            f"Denied scope {clean_scope!r}: hire {hire_id!r} is 'fixture_sandbox_only' "
            "and is structurally barred from 'propose_patch' and 'execute_assignment'"
        )

    perm_id = f"perm_{uuid.uuid4().hex[:14]}"
    granted_at = utc_now_iso()
    conn.execute(
        """
        INSERT INTO workforce_execution_permissions (
            permission_id, agent_id, hire_id, scope, granted_by,
            is_active, granted_at, revoked_at
        ) VALUES (?, ?, ?, ?, ?, 1, ?, NULL)
        """,
        (perm_id, agent_id, hire_id, clean_scope, granted_by.strip() or "operator", granted_at),
    )
    conn.commit()
    return ExecutionPermission(
        permission_id=perm_id,
        agent_id=agent_id,
        hire_id=hire_id,
        scope=clean_scope,
        granted_by=granted_by.strip() or "operator",
        is_active=True,
        granted_at=granted_at,
        revoked_at=None,
    )


def revoke_permission(conn: sqlite3.Connection, permission_id: str) -> ExecutionPermission:
    """Revoke an existing execution permission by ID."""
    row = conn.execute(
        "SELECT * FROM workforce_execution_permissions WHERE permission_id = ?",
        (permission_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Unknown execution permission_id: {permission_id!r}")

    revoked_at = utc_now_iso()
    conn.execute(
        """
        UPDATE workforce_execution_permissions
        SET is_active = 0, revoked_at = ?
        WHERE permission_id = ?
        """,
        (revoked_at, permission_id),
    )
    conn.commit()
    updated = conn.execute(
        "SELECT * FROM workforce_execution_permissions WHERE permission_id = ?",
        (permission_id,),
    ).fetchone()
    assert updated is not None
    return _row_to_permission(updated)


def list_permissions(
    conn: sqlite3.Connection,
    agent_id: str,
    *,
    active_only: bool = False,
) -> list[ExecutionPermission]:
    """List execution permissions for a workforce agent."""
    sql = "SELECT * FROM workforce_execution_permissions WHERE agent_id = ?"
    params: list[str] = [agent_id]
    if active_only:
        sql += " AND is_active = 1 AND revoked_at IS NULL"
    sql += " ORDER BY granted_at DESC, permission_id ASC"
    rows = conn.execute(sql, tuple(params)).fetchall()
    return [_row_to_permission(r) for r in rows]


def require_permission(
    conn: sqlite3.Connection,
    agent_id: str,
    scope: str,
) -> ExecutionPermission:
    """Runtime guard ensuring agent holds an active permission for scope before execution."""
    clean_scope = (scope or "").strip()
    if clean_scope not in VALID_PERMISSION_SCOPES or clean_scope == "none":
        raise PermissionDeniedError(
            f"Invalid or non-executable required scope {scope!r} for agent {agent_id!r}"
        )

    rows = conn.execute(
        """
        SELECT p.*, h.hire_tier, h.status AS hire_status
        FROM workforce_execution_permissions p
        JOIN workforce_hires h ON h.hire_id = p.hire_id
        WHERE p.agent_id = ?
          AND p.scope = ?
          AND p.is_active = 1
          AND p.revoked_at IS NULL
          AND h.status = 'active'
        ORDER BY p.granted_at DESC
        """,
        (agent_id, clean_scope),
    ).fetchall()

    for row in rows:
        hire_tier = str(row["hire_tier"])
        if hire_tier == "fixture_sandbox_only" and clean_scope in RESTRICTED_FIXTURE_SCOPES:
            continue
        return _row_to_permission(row)

    raise PermissionDeniedError(
        f"Agent {agent_id!r} lacks active execution permission for scope {clean_scope!r}"
    )
