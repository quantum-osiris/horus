"""Pydantic structured output schemas for the Google Antigravity OTOC Mission Agent."""

from __future__ import annotations

from pydantic import BaseModel, Field


class SampleProblemRecord(BaseModel):
    problem: str = Field(..., description="Problem identifier: S1, S2, or S3")
    num_qubits: int
    oracle_passed: bool
    max_oracle_error: float
    csv_path: str
    csv_sha256: str
    expected_score_points: int = Field(..., description="Expected competition points out of 100")


class CalibrationFinding(BaseModel):
    problem: str = Field(..., description="Sample problem used for calibration (S2 or S3)")
    method: str = Field(..., description="Approximation method (mps or pauli-path)")
    best_setting: str = Field(..., description="Best tested bond dimension or threshold")
    achieved_r_squared: float
    official_score_100: int
    transfer_lesson: str = Field(..., description="Actionable transfer rule for G1-G4")


class GradedAttackPlan(BaseModel):
    problem: str = Field(..., description="Hidden graded circuit ID: G1, G2, G3, or G4")
    num_qubits: int
    points: int
    recommended_device: str
    options_summary: str
    estimated_budget_usd: float
    paid_execution_status: str = Field(
        ..., description="Must remain DRY_RUN_AWAITING_OPERATOR_APPROVAL until approved"
    )


class OTOCMissionBrief(BaseModel):
    """Structured final mission brief emitted via Google Antigravity `response_schema`."""

    mission_status: str
    total_sample_points_ready: int
    sample_records: list[SampleProblemRecord]
    calibration_findings: list[CalibrationFinding]
    graded_plans: list[GradedAttackPlan]
    ledger_verified: bool
    ledger_block_count: int
    ledger_head_sha256: str
    ledger_merkle_root: str
    paid_policy_gate_enforced: bool
    operator_approval_required_for: list[str]
