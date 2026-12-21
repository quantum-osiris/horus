"""
OSIRIS Authority: Layer 0 Static Policy Gate & AST Policy Validator
===================================================================
Classification: L0 Static Policy Gate (Pre-compilation AST Filter)
Notice:
This component is a static syntax and structural policy gate.
It does NOT constitute formal verification or an isolated OS sandbox.
"""

from __future__ import annotations

import ast
import hashlib
from dataclasses import dataclass
from typing import Set, Tuple, Optional


class SourceParseError(Exception):
    """Raised when candidate source code cannot be parsed into a valid AST."""
    def __init__(self, message: str, raw_snippet: str = ""):
        super().__init__(message)
        self.raw_snippet = raw_snippet


class PolicyViolationError(Exception):
    """Raised when an AST violates static structural security policy."""
    def __init__(self, rule_name: str, detail: str, node: Optional[ast.AST] = None):
        super().__init__(f"Policy Violation [{rule_name}]: {detail}")
        self.rule_name = rule_name
        self.detail = detail
        self.lineno = getattr(node, "lineno", None)


@dataclass(frozen=True)
class PolicyValidationResult:
    is_valid: bool
    payload_sha256: str
    code_byte_size: int
    ast_node_count: int
    max_depth: int
    status_label: str
    rejection_reason: Optional[str] = None


class ASTPolicyValidator(ast.NodeVisitor):
    """
    L0 Static Policy Gate.
    Enforces whitelist module constraints, blocks dangerous system calls,
    and enforces syntactic complexity limits.
    """
    ALLOWED_MODULES: Set[str] = {"math", "numpy", "qiskit", "scipy"}
    DEV_ALLOWED_MODULES: Set[str] = {
        "math", "numpy", "qiskit", "scipy", "ast", "typing", "dataclasses", "pathlib", "json"
    }
    BLOCKED_FUNCTIONS: Set[str] = {
        "eval", "exec", "open", "__import__", "compile",
        "system", "run", "popen", "spawn", "fork"
    }
    BLOCKED_ATTRIBUTES: Set[str] = {
        "__subclasses__", "__globals__", "__builtins__", "__bases__", "__class__"
    }

    def __init__(
        self,
        max_depth: int = 40,
        max_nodes: int = 1000,
        allowed_modules: Optional[Set[str]] = None,
    ):
        self.max_depth_limit = max_depth
        self.max_node_limit = max_nodes
        self.allowed_modules = set(allowed_modules) if allowed_modules is not None else set(self.ALLOWED_MODULES)
        self.current_depth = 0
        self.max_observed_depth = 0
        self.total_nodes = 0

    def generic_visit(self, node: ast.AST):
        self.total_nodes += 1
        self.current_depth += 1
        if self.current_depth > self.max_observed_depth:
            self.max_observed_depth = self.current_depth

        if self.total_nodes > self.max_node_limit:
            raise PolicyViolationError(
                "COMPLEXITY_EXCEEDED",
                f"AST node count ({self.total_nodes}) exceeds maximum limit of {self.max_node_limit}.",
                node
            )
        if self.current_depth > self.max_depth_limit:
            raise PolicyViolationError(
                "DEPTH_EXCEEDED",
                f"AST nesting depth ({self.current_depth}) exceeds maximum limit of {self.max_depth_limit}.",
                node
            )

        super().generic_visit(node)
        self.current_depth -= 1

    def visit_Import(self, node: ast.Import):
        # Direct imports like 'import os' or 'import sys' are blocked.
        for alias in node.names:
            base_mod = alias.name.split(".")[0]
            if base_mod not in self.allowed_modules:
                raise PolicyViolationError(
                    "DISALLOWED_IMPORT",
                    f"Direct import of module '{alias.name}' violates whitelist criteria.",
                    node
                )
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom):
        if not node.module:
            raise PolicyViolationError("RELATIVE_IMPORT_BLOCKED", "Relative imports are prohibited.", node)
        base_mod = node.module.split(".")[0]
        if base_mod not in self.allowed_modules:
            raise PolicyViolationError(
                "DISALLOWED_IMPORT_FROM",
                f"ImportFrom module '{node.module}' violates whitelist criteria.",
                node
            )
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        # Check direct calls (e.g. eval(), open())
        if isinstance(node.func, ast.Name):
            if node.func.id in self.BLOCKED_FUNCTIONS:
                raise PolicyViolationError(
                    "BANNED_FUNCTION_CALL",
                    f"Direct call to system invocation routine '{node.func.id}()' is prohibited.",
                    node
                )
        # Check attribute calls (e.g. os.system(), subprocess.run())
        elif isinstance(node.func, ast.Attribute):
            if node.func.attr in self.BLOCKED_FUNCTIONS:
                raise PolicyViolationError(
                    "BANNED_ATTRIBUTE_CALL",
                    f"Invocation of restricted attribute routine '.{node.func.attr}()' is prohibited.",
                    node
                )
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute):
        # Prevent Python introspection / sandbox escape vectors
        if node.attr in self.BLOCKED_ATTRIBUTES:
            raise PolicyViolationError(
                "INTROSPECTION_BLOCKED",
                f"Access to introspection attribute '{node.attr}' is prohibited.",
                node
            )
        self.generic_visit(node)


def validate_source_code(
    source_code: str,
    max_bytes: int = 100_000,
    max_depth: int = 40,
    max_nodes: int = 1000,
    allowed_modules: Optional[Set[str]] = None,
) -> PolicyValidationResult:
    """
    Executes L0 static policy validation against candidate source code.
    Fails closed with observable errors:
      - SourceParseError: Code failed syntax parsing.
      - PolicyViolationError: Code violated whitelist or call bans.
    """
    encoded_bytes = source_code.encode("utf-8")
    byte_size = len(encoded_bytes)
    payload_sha256 = hashlib.sha256(encoded_bytes).hexdigest()

    if byte_size > max_bytes:
        raise PolicyViolationError(
            "SIZE_EXCEEDED",
            f"Payload size ({byte_size} bytes) exceeds maximum allowance ({max_bytes} bytes)."
        )

    try:
        parsed_ast = ast.parse(source_code)
    except SyntaxError as e:
        raise SourceParseError(
            f"SOURCE_PARSE_FAILED: Line {e.lineno}, Col {e.offset}: {e.msg}",
            raw_snippet=source_code[:200]
        ) from e

    validator = ASTPolicyValidator(max_depth=max_depth, max_nodes=max_nodes, allowed_modules=allowed_modules)
    validator.visit(parsed_ast)

    return PolicyValidationResult(
        is_valid=True,
        payload_sha256=payload_sha256,
        code_byte_size=byte_size,
        ast_node_count=validator.total_nodes,
        max_depth=validator.max_observed_depth,
        status_label="POLICY_VALIDATED"
    )
