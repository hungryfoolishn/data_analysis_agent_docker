"""Persistent metadata context layered onto the existing analysis session."""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from langgraph_langchain.data.assets import DataAsset, hash_dataframe, hash_file, hash_file_stable
from langgraph_langchain.evidence.models import CanonicalEvidence
from langgraph_langchain.analysis_intelligence.confirmation import ConfirmationLedger
from langgraph_langchain.evidence.registry import EvidenceRegistry
from langgraph_langchain.runtime.outcome import RuntimeOutcome, derive_runtime_status
from langgraph_langchain.data.snapshots import (
    SnapshotIntegrityError,
    SnapshotNotFoundError,
    SnapshotReference,
    SnapshotStore,
    SnapshotValidationError,
    new_snapshot_id,
)
from langgraph_langchain.runtime.asset_resolver import (
    AssetInputConflictError,
    AssetResolutionError,
    AssetResolver,
)
from langgraph_langchain.schemas import (
    EvidenceItem,
    ExecutionOutputAsset,
    Finding,
    OutputAssetBinding,
    ResolvedLogicalRef,
    VerificationResult,
)
from langgraph_langchain.runtime.models import (
    AnalysisRun,
    AnalysisTask,
    ExecutionResult,
    PlanConfirmation,
    PlanRevision,
    RuntimeArtifact,
    RuntimePlanStep,
    new_id,
    utc_now,
)
from langgraph_langchain.runtime.identity import RuntimeIdentityContext
from langgraph_langchain.runtime.plans import (
    AnalysisPlan,
    PlanExecutionValidationError,
    validate_plan,
    validate_runtime_plan,
)
from langgraph_langchain.runtime.output_bindings import (
    OutputBindingConflictError,
    OutputBindingNotFoundError,
    OutputBindingRegistry,
    classify_input_reference,
    parse_logical_reference,
)
from langgraph_langchain.runtime.scheduler import TaskScheduler
from langgraph_langchain.runtime.runner import TaskRunner
from langgraph_langchain.runtime.executor import TaskExecutor
from langgraph_langchain.runtime.finding_builder import FindingProvenanceError
from langgraph_langchain.runtime.learning import (
    LearningMemoryStore,
    LearningSnapshot,
    TaskEvaluation,
    build_task_evaluation,
)
_RUNTIME_STATE_FILE = ".analysis_runtime.json"
_RUN_HISTORY_DIR = ".analysis_runs"
logger = logging.getLogger(__name__)


class BindingResolutionError(RuntimeError):
    """Raised when logical input references cannot be resolved (v3 §7.1)."""
_ARTIFACT_TYPES = {
    ".png": "chart",
    ".jpg": "chart",
    ".jpeg": "chart",
    ".svg": "chart",
    ".csv": "table",
    ".xlsx": "table",
    ".xls": "table",
    ".parquet": "table",
    ".md": "report",
    ".html": "report",
    ".py": "code",
}


def _semantic_context_identity(context: Optional[dict]) -> Optional[tuple[str, str, str]]:
    if not context:
        return None
    return (
        str(context.get("contract_version") or ""),
        str(context.get("provider") or ""),
        str(context.get("context_version") or ""),
    )


class AnalysisRuntime:
    """Own task/run metadata without taking ownership of dataframe memory."""

    def __init__(
        self,
        *,
        workspace_dir: Path,
        session_id: str,
        question: str,
        owner_id: Optional[str] = None,
        external_context: Optional[dict] = None,
        force_new_run: bool = False,
        parent_run_id: Optional[str] = None,
        retry_of_step_id: Optional[str] = None,
        plan_first: bool = False,
        snapshot_store: Optional[SnapshotStore] = None,
    ) -> None:
        self.workspace_dir = workspace_dir.resolve()
        self.snapshot_store = snapshot_store or SnapshotStore(
            self.workspace_dir / ".data_snapshots"
        )
        self.session_id = session_id or "default"
        self.identity = RuntimeIdentityContext.create(
            session_id=self.session_id,
            owner_id=owner_id,
        )
        self.owner_id = self.identity.owner_id
        self.assets: dict[str, DataAsset] = {}
        self.artifacts: dict[str, RuntimeArtifact] = {}
        self.evidence_registry = EvidenceRegistry(
            assets=self.assets,
            artifacts=self.artifacts,
            executions=self._lookup_execution,
        )
        self.asset_resolver = AssetResolver(
            assets=self.assets,
            snapshot_store=self.snapshot_store,
        )
        self.output_bindings = OutputBindingRegistry()
        self.executions: list[ExecutionResult] = []
        self.findings: list[dict[str, Any]] = []
        self.metric_definitions: list[dict[str, Any]] = []
        self.assumptions: list[dict[str, Any]] = []
        self.plan: Optional[AnalysisPlan] = None
        self.scheduler: Optional[TaskScheduler] = None
        self.executor: Optional[TaskExecutor] = None
        self.runner: Optional[TaskRunner] = None
        self.controller: Optional[object] = None
        self.verifications: list[VerificationResult] = []
        self.evidence: list[EvidenceItem] = []
        self.failures: list[dict[str, Any]] = []
        self.evaluations: list[TaskEvaluation] = []
        self.execution_namespace: dict[str, Any] = {}
        # R0-A: append-only confirmation ledger (semantic trust single source)
        self.confirmation_ledger = ConfirmationLedger()
        # R0-C: semantic admission decisions registered at planning time; the
        # execution tool re-validates them (executor cannot bypass the gate).
        self.semantic_approvals: dict[str, dict[str, Any]] = {}
        self.learning_memory = LearningMemoryStore(
            self.workspace_dir / ".analysis_learning.json"
        )
        self.status: str = "created"
        if force_new_run:
            self._create_retry_run(
                question=question,
                external_context=external_context,
                parent_run_id=parent_run_id,
                retry_of_step_id=retry_of_step_id,
            )
            return
        if self._restore(question, external_context):
            return
        self.task = AnalysisTask(
            session_id=self.session_id,
            owner_id=self.owner_id,
            question=question,
            constraints=dict((external_context or {}).get("constraints") or {}),
            external_context=external_context,
        )
        self.run = AnalysisRun(task_id=self.task.task_id)
        if plan_first:
            self.plan = self.propose_default_plan(question)
        self.status = self.run.status
        self._persist()

    @property
    def state_path(self) -> Path:
        return self.workspace_dir / _RUNTIME_STATE_FILE

    @property
    def run_history_dir(self) -> Path:
        return self.workspace_dir / _RUN_HISTORY_DIR

    def register_dataframe(
        self,
        *,
        dataframe,
        source_path: Path,
        source_type: Optional[str] = None,
        sheet_name: Optional[str] = None,
        source_metadata: Optional[dict] = None,
    ) -> DataAsset:
        asset = DataAsset.from_dataframe(
            dataframe=dataframe,
            source_path=source_path,
            source_type=source_type,
            sheet_name=sheet_name,
            source_metadata=source_metadata,
        )
        for existing in self.assets.values():
            if (
                existing.location == asset.location
                and existing.content_hash == asset.content_hash
                and existing.sheet_name == asset.sheet_name
            ):
                return existing
        self.assets[asset.asset_id] = asset
        if asset.asset_id not in self.task.input_asset_ids:
            self.task.input_asset_ids.append(asset.asset_id)
        self._persist()
        return asset

    @staticmethod
    def _sqlite_provenance_matches(
        existing: DataAsset,
        *,
        content_hash: str,
        source_identity: str,
        query_fingerprint: str,
        query_type: str,
        table_name: Optional[str],
        selected_columns: tuple[str, ...],
        row_count: int,
        truncated: bool,
    ) -> bool:
        """Return whether provenance and content are identical for reuse."""
        metadata = existing.source_metadata
        return (
            existing.source_type == "sqlite"
            and existing.content_hash == content_hash
            and metadata.get("source_identity") == source_identity
            and metadata.get("query_fingerprint") == query_fingerprint
            and metadata.get("query_type") == query_type
            and metadata.get("table_name") == table_name
            and metadata.get("selected_columns") == list(selected_columns)
            and metadata.get("row_count") == row_count
            and metadata.get("truncated") == truncated
        )

    @staticmethod
    def _sqlite_snapshot_reference(asset: DataAsset) -> SnapshotReference:
        payload = asset.source_metadata.get("snapshot_reference")
        if not isinstance(payload, dict):
            raise SnapshotValidationError(
                "Existing SQLite asset has no snapshot reference"
            )
        try:
            return SnapshotReference.model_validate(payload)
        except Exception as exc:
            raise SnapshotValidationError(
                "Existing SQLite asset has an invalid snapshot reference"
            ) from exc

    def register_sqlite_result(
        self,
        *,
        result,
        name: Optional[str] = None,
        execution_id: Optional[str] = None,
    ) -> DataAsset:
        """Register a bounded SQLite read with a verified data snapshot."""
        dataframe = getattr(result, "dataframe", None)
        metadata = getattr(result, "metadata", None)
        if dataframe is None or metadata is None:
            raise ValueError("result must be a BoundedReadResult")

        query_fingerprint = getattr(metadata, "query_sha256", None)
        query_type = getattr(metadata, "query_type", None)
        source_identity = getattr(metadata, "source_identity", None)
        table_name = getattr(metadata, "table_name", None)
        selected_columns = tuple(
            getattr(metadata, "selected_columns", ()) or ()
        )
        row_count = int(len(dataframe))
        truncated = bool(getattr(metadata, "truncated", False))
        if getattr(metadata, "source_type", None) != "sqlite":
            raise ValueError("Only SQLite bounded reads can be registered here")
        if not source_identity:
            raise ValueError("SQLite result is missing source_identity")
        if query_type not in {"table", "sql"}:
            raise ValueError("SQLite result is missing a valid query_type")
        if query_type == "table" and not table_name:
            raise ValueError("SQLite table reads must include table_name")
        if not query_fingerprint:
            raise ValueError("SQLite result is missing query_fingerprint")

        content_hash = hash_dataframe(dataframe)
        for existing in self.assets.values():
            if self._sqlite_provenance_matches(
                existing,
                content_hash=content_hash,
                source_identity=source_identity,
                query_fingerprint=query_fingerprint,
                query_type=query_type,
                table_name=table_name,
                selected_columns=selected_columns,
                row_count=row_count,
                truncated=truncated,
            ):
                reference = self._sqlite_snapshot_reference(existing)
                if not self.snapshot_store.exists(reference):
                    raise SnapshotNotFoundError(
                        f"Snapshot is missing for asset {existing.asset_id}"
                    )
                linked_existing = (
                    existing.asset_id not in self.task.input_asset_ids
                )
                if linked_existing:
                    self.task.input_asset_ids.append(existing.asset_id)
                    try:
                        self._persist()
                    except Exception:
                        self.task.input_asset_ids.remove(existing.asset_id)
                        raise
                return existing

        reference = self.snapshot_store.save(
            dataframe,
            snapshot_id=new_snapshot_id(),
            content_hash=content_hash,
        )
        added_asset = False
        linked_asset = False
        asset = None
        try:
            asset = DataAsset.from_sqlite_query(
                dataframe=dataframe,
                source_identity=source_identity,
                query_fingerprint=query_fingerprint,
                query_type=query_type,
                table_name=table_name,
                selected_columns=selected_columns,
                truncated=truncated,
                source_metadata={
                    "snapshot_reference": reference.model_dump(mode="json"),
                    "execution_id": execution_id,
                },
                name=name,
            )
            added_asset = asset.asset_id not in self.assets
            linked_asset = asset.asset_id not in self.task.input_asset_ids
            if added_asset:
                self.assets[asset.asset_id] = asset
            if linked_asset:
                self.task.input_asset_ids.append(asset.asset_id)
            self._persist()
        except Exception:
            self.snapshot_store.delete(reference)
            if added_asset and asset is not None:
                self.assets.pop(asset.asset_id, None)
            if (
                linked_asset
                and asset is not None
                and asset.asset_id in self.task.input_asset_ids
            ):
                self.task.input_asset_ids.remove(asset.asset_id)
            raise
        return asset

    def register_fetch_result(self, result) -> DataAsset:
        """Register an adapter FetchResult as a snapshot-backed DataAsset.

        B8.1: the acquisition bridge between the Data Acquisition Platform and
        the analysis runtime.  Reuses the DataAsset + SnapshotStore mechanisms
        (no second registration system).  Dedup: an existing asset with the
        same dataset_id and content_hash is returned unchanged.  The
        snapshot/registration transaction mirrors register_sqlite_result.
        """
        from langgraph_langchain.data.assets import SchemaSnapshot

        frame = result.dataframe
        dataset_id = str(result.dataset_metadata.get("dataset_id", result.dataset_id))
        for existing in self.assets.values():
            metadata = existing.source_metadata or {}
            if (
                metadata.get("dataset_id") == dataset_id
                and existing.content_hash == result.content_hash
            ):
                if self._snapshot_restorable(metadata):
                    return existing
                # B8.8: the dedup candidate lost its snapshot (e.g. workspace
                # cleanup); never return an unrestorable asset. Fall through
                # and register a fresh snapshot-backed asset.
                break

        added = False
        linked = False
        asset = None
        snapshot_reference = None
        try:
            snapshot_reference = self.snapshot_store.save(
                frame,
                snapshot_id=new_snapshot_id(),
                content_hash=hash_dataframe(frame),
                metadata={"dataset_id": dataset_id, "adapter_id": result.adapter_id},
            )
            fetch_metadata = dict(result.fetch_metadata or {})
            asset = DataAsset(
                name=dataset_id,
                source_type=f"adapter:{result.adapter_id}",
                content_hash=result.content_hash,
                schema_snapshot=SchemaSnapshot.from_dataframe(frame),
                source_metadata={
                    "acquisition": "adapter",
                    "snapshot_reference": snapshot_reference.model_dump(mode="json"),
                    "dataset_id": dataset_id,
                    "source_id": result.adapter_id,
                    "adapter_version": result.adapter_version,
                    "request_parameters": dict(result.source_metadata.get("request", {})),
                    "source_url": result.dataset_metadata.get("source_url"),
                    "unit": result.dataset_metadata.get("unit"),
                    "frequency": result.dataset_metadata.get("frequency"),
                    "fetched_at": fetch_metadata.get("fetched_at"),
                    "observation_period": (
                        list(result.observation_period)
                        if result.observation_period
                        else fetch_metadata.get("observation_period")
                    ),
                    "release_date": result.release_date,
                    "revision": result.revision,
                    "quality_report": {
                        "status": result.quality_report.status,
                        "issues": list(result.quality_report.issues),
                        "warnings": list(result.quality_report.warnings),
                    },
                },
            )
            added = asset.asset_id not in self.assets
            linked = asset.asset_id not in self.task.input_asset_ids
            if added:
                self.assets[asset.asset_id] = asset
            if linked:
                self.task.input_asset_ids.append(asset.asset_id)
            self._persist()
        except Exception:
            if added and asset is not None:
                self.assets.pop(asset.asset_id, None)
            if (
                linked
                and asset is not None
                and asset.asset_id in self.task.input_asset_ids
            ):
                self.task.input_asset_ids.remove(asset.asset_id)
            if snapshot_reference is not None:
                self.snapshot_store.delete(snapshot_reference)
            raise
        return asset

    def _snapshot_restorable(self, metadata: Mapping[str, Any]) -> bool:
        """True when a stored asset still has an existing snapshot file (B8.8)."""
        reference = metadata.get("snapshot_reference")
        if not isinstance(reference, Mapping):
            return False
        location = reference.get("snapshot_location")
        if not isinstance(location, str) or not location:
            return False
        path = self.snapshot_store.root / location
        try:
            resolved = path.resolve()
            resolved.relative_to(self.snapshot_store.root)
        except (ValueError, OSError):
            return False
        return resolved.is_file()

    def build_runtime_outcome(
        self,
        *,
        runtime_mode: str,
        report=None,
        fallback_used: bool = False,
        error_code: str | None = None,
    ) -> RuntimeOutcome:
        """Derive a terminal Runtime outcome from persisted execution state."""
        tasks = list(self.scheduler.tasks) if self.scheduler else []
        completed = sum(task.status == "succeeded" for task in tasks)
        failed = sum(task.status == "failed" for task in tasks)
        status = derive_runtime_status(tasks)
        if report is not None:
            evidence_ids = tuple(
                evidence_id
                for finding in report.findings
                for evidence_id in finding.supported_by
            )
        else:
            evidence_ids = tuple(
                evidence.evidence_id
                for evidence in self.evidence_registry.list(
                    statuses={"verified"}
                )
            )
        return RuntimeOutcome(
            run_id=self.run.run_id,
            status=status,
            runtime_mode=runtime_mode,
            report_id=report.report_id if report is not None else None,
            completed_steps=completed,
            failed_steps=failed,
            evidence_ids=evidence_ids,
            error_code=error_code
            or (None if report is not None else "report_not_generated"),
            fallback_used=fallback_used,
        )

    def build_verified_report(self):
        """Build and validate a deterministic report from verified evidence."""
        from langgraph_langchain.runtime.analysis_report import (
            ReportFinding,
            build_analysis_report,
            render_analysis_report,
            validate_analysis_report,
        )

        evidence_records = self.evidence_registry.report_records()
        verified = self.evidence_registry.list(statuses={"verified"})
        if not verified:
            return None, None
        tasks = list(self.scheduler.tasks) if self.scheduler else []
        failed_steps = sum(task.status == "failed" for task in tasks)
        skipped_steps = sum(task.status == "skipped" for task in tasks)
        findings = []
        asset_limitations = [
            f"Restored asset {asset.asset_id} is {state}; current report trust is degraded."
            for asset in self.assets.values()
            if (state := self._asset_restore_state(asset)) in {
                "UNVERIFIABLE", "MISSING", "STALE", "VALIDATION_FAILED"
            }
        ]
        for index, evidence in enumerate(verified, start=1):
            evidence_limitations = (
                ["The SQLite result was truncated."]
                if evidence.source_metadata.get("truncated")
                else []
            )
            limitations = [*asset_limitations, *evidence_limitations]
            findings.append(
                ReportFinding(
                    finding_id=f"F{index:03d}",
                    claim="The deterministic analysis step completed successfully.",
                    supported_by=[evidence.evidence_id],
                    # B8: report provenance includes both the produced output
                    # assets and the consumed input assets (data source
                    # disclosure, toDo.md Phase 2 acceptance).
                    referenced_asset_ids=list(
                        dict.fromkeys(
                            [
                                *(evidence.output_asset_ids or []),
                                *(evidence.input_asset_ids or []),
                            ]
                        )
                    ),
                    calculation_ref=f"{evidence.tool_name}:{evidence.execution_id}",
                    limitation_notes=limitations,
                )
            )
        artifact_ids = list(
            dict.fromkeys(
                artifact_id
                for evidence in verified
                for artifact_id in evidence.artifact_ids
            )
        )
        limitations = [
            "This report contains deterministic execution results, not LLM-generated business insights."
        ]
        limitations.extend(asset_limitations)
        if any(evidence.source_metadata.get("truncated") for evidence in verified):
            limitations.append("One or more SQLite results were truncated.")
        report = build_analysis_report(
            task_id=self.task.task_id,
            user_goal=self.task.question,
            status=(
                "success"
                if failed_steps == 0 and skipped_steps == 0
                else "partial_success"
            ),
            executive_summary=(
                "The structured Runtime plan completed with verified evidence."
                if failed_steps == 0 and skipped_steps == 0
                else "The structured Runtime plan completed partially with verified evidence."
            ),
            findings=findings,
            artifact_ids=artifact_ids,
            limitations=limitations,
        )
        validation = validate_analysis_report(
            report,
            evidence_records=evidence_records,
            asset_ids=set(self.assets),
            artifact_ids=set(self.artifacts),
        )
        if not validation.is_valid:
            raise ValueError(
                "Runtime report validation failed: " + "; ".join(validation.errors)
            )
        return report, render_analysis_report(report)

    @staticmethod
    def _asset_restore_state(asset: DataAsset) -> str | None:
        integrity = asset.source_metadata.get("restore_integrity")
        if not isinstance(integrity, dict):
            return None
        return integrity.get("status") if isinstance(integrity.get("status"), str) else None

    @staticmethod
    def _restore_integrity(
        *,
        status: str,
        reason: str | None = None,
        algorithm: str | None = None,
    ) -> dict[str, str | None]:
        payload: dict[str, str | None] = {"status": status, "reason": reason}
        if algorithm is not None:
            payload["algorithm"] = algorithm
        return payload

    def _validate_restored_assets(self, assets: Mapping[str, DataAsset]) -> None:
        """Re-establish asset trust from current content, not persisted trust."""
        for asset in assets.values():
            result = self._verify_restored_asset(asset)
            asset.source_metadata["restore_integrity"] = result

    def _verify_restored_asset(self, asset: DataAsset) -> dict[str, str | None]:
        metadata = asset.source_metadata or {}
        snapshot_payload = metadata.get("snapshot_reference")

        if isinstance(snapshot_payload, dict):
            try:
                reference = SnapshotReference.model_validate(snapshot_payload)
            except Exception as exc:
                logger.warning(
                    "restored_asset_reference_invalid asset_id=%s error=%s",
                    asset.asset_id,
                    exc,
                )
                return self._restore_integrity(
                    status="VALIDATION_FAILED", reason="invalid_snapshot_reference"
                )
            if asset.content_hash is None:
                return self._restore_integrity(
                    status="UNVERIFIABLE", reason="missing_content_hash"
                )
            try:
                dataframe = self.snapshot_store.load(reference)
                actual_hash = hash_dataframe(dataframe)
            except SnapshotNotFoundError as exc:
                logger.warning(
                    "restored_asset_snapshot_missing asset_id=%s error=%s",
                    asset.asset_id,
                    exc,
                )
                return self._restore_integrity(status="MISSING", reason="snapshot_missing")
            except SnapshotIntegrityError as exc:
                logger.warning(
                    "restored_asset_snapshot_integrity_failed asset_id=%s error=%s",
                    asset.asset_id,
                    exc,
                )
                return self._restore_integrity(status="STALE", reason="snapshot_integrity_mismatch")
            except Exception as exc:
                logger.warning(
                    "restored_asset_snapshot_validation_failed asset_id=%s error=%s",
                    asset.asset_id,
                    exc,
                )
                return self._restore_integrity(
                    status="VALIDATION_FAILED", reason="snapshot_validation_failed"
                )
            if actual_hash == asset.content_hash:
                return self._restore_integrity(
                    status="VERIFIED",
                    algorithm="sha256:dataframe-canonical-v1",
                )
            return self._restore_integrity(status="STALE", reason="content_hash_mismatch")

        location = asset.location
        if not isinstance(location, str) or not location:
            return self._restore_integrity(
                status="UNVERIFIABLE", reason="unsupported_content_representation"
            )
        path = Path(location)
        if not path.is_absolute():
            return self._restore_integrity(
                status="VALIDATION_FAILED", reason="relative_asset_path"
            )
        if not path.is_file():
            return self._restore_integrity(status="MISSING", reason="file_missing")
        if asset.content_hash is None:
            return self._restore_integrity(
                status="UNVERIFIABLE", reason="missing_content_hash"
            )
        if asset.source_type == "sqlite_database" and (
            Path(str(path) + "-wal").is_file()
            or Path(str(path) + "-shm").is_file()
        ):
            return self._restore_integrity(
                status="UNVERIFIABLE", reason="sqlite_sidecars_present"
            )
        try:
            actual_hash, stable = hash_file_stable(path)
        except Exception as exc:
            logger.warning(
                "restored_asset_hash_failed asset_id=%s error=%s", asset.asset_id, exc
            )
            return self._restore_integrity(
                status="VALIDATION_FAILED", reason="hash_read_failed"
            )
        if not stable:
            return self._restore_integrity(
                status="VALIDATION_FAILED", reason="unstable_file_read"
            )
        if actual_hash == asset.content_hash:
            return self._restore_integrity(
                status="VERIFIED", algorithm="sha256:file-stream-v1"
            )
        return self._restore_integrity(status="STALE", reason="content_hash_mismatch")

    def _revalidate_restored_canonical_evidence(self) -> None:
        """Re-run registry verification against restored current content."""
        for evidence in self.evidence_registry.records():
            try:
                self.verify_canonical_evidence(evidence.evidence_id)
            except Exception as exc:
                logger.warning(
                    "restored_canonical_evidence_validation_failed "
                    "execution_id=%s evidence_id=%s error=%s",
                    evidence.execution_id,
                    evidence.evidence_id,
                    exc,
                )

    def _revalidate_restored_evidence(self) -> None:
        """Fail closed for persisted legacy evidence after asset revalidation."""
        failed_states = {"MISSING", "STALE", "VALIDATION_FAILED"}
        degraded_states = failed_states | {"UNVERIFIABLE"}
        for evidence in self.evidence:
            asset_states: dict[str, str] = {}
            blocked = False
            unknown_asset = False
            for asset_id in evidence.source_asset_ids:
                asset = self.assets.get(asset_id)
                if asset is None:
                    unknown_asset = True
                    continue
                state = self._asset_restore_state(asset)
                if state is None:
                    state = "UNVERIFIABLE"
                asset_states[asset_id] = state
                if state in degraded_states:
                    blocked = True

            previous_status = evidence.verification_status
            linked_verification = next(
                (
                    item
                    for item in self.verifications
                    if item.verification_id == evidence.verification_result_id
                ),
                None,
            )
            executions_ok = bool(evidence.source_execution_ids) and all(
                self._lookup_execution(execution_id) is not None
                and getattr(self._lookup_execution(execution_id), "status", None)
                == "succeeded"
                for execution_id in evidence.source_execution_ids
            )
            artifacts_ok = all(
                artifact_id in self.artifacts
                and Path(self.artifacts[artifact_id].path).is_file()
                for artifact_id in evidence.source_artifact_ids
            )
            retain_verified = (
                previous_status == "verified"
                and not blocked
                and not unknown_asset
                and linked_verification is not None
                and linked_verification.status == "passed"
                and executions_ok
                and artifacts_ok
                and bool(evidence.source_asset_ids or evidence.source_artifact_ids)
            )
            if any(
                asset_states.get(asset_id) in failed_states
                for asset_id in asset_states
            ) or unknown_asset:
                evidence.verification_status = "failed"
                reason = (
                    "unknown_source_asset"
                    if unknown_asset
                    else "degraded_source_asset"
                )
                result_status = "failed"
            elif retain_verified:
                evidence.verification_status = "verified"
                reason = "current_sources_and_original_verification_revalidated"
                result_status = "passed"
            else:
                evidence.verification_status = "unverified"
                reason = (
                    "legacy_evidence_not_recomputable"
                    if not evidence.source_asset_ids
                    else "source_assets_verified_legacy_proof_not_recomputable"
                )
                result_status = "skipped"

            verification_id = f"restore_evidence_{evidence.evidence_id}"
            result = VerificationResult(
                verification_id=verification_id,
                run_id=self.run.run_id,
                task_id=(
                    self.executions[-1].task_id
                    if evidence.source_execution_ids
                    and self._lookup_execution(evidence.source_execution_ids[-1])
                    else None
                ),
                execution_id=(
                    evidence.source_execution_ids[-1]
                    if evidence.source_execution_ids
                    else None
                ),
                evidence_id=evidence.evidence_id,
                check_type="custom",
                status=result_status,
                passed=result_status == "passed",
                expected="current source-asset integrity and independent evidence proof",
                actual={
                    "previous_status": previous_status,
                    "asset_states": asset_states,
                    "has_source_assets": bool(evidence.source_asset_ids),
                },
                message="Restored legacy evidence is not trusted without revalidation.",
                details={"reason": reason},
            )
            self.verifications = [
                item
                for item in self.verifications
                if item.verification_id != verification_id
            ]
            self.verifications.append(result)
            evidence.verification_result_id = verification_id

    def _lookup_execution(self, execution_id: str):
        return next(
            (
                item
                for item in self.executions
                if item.execution_id == execution_id
            ),
            None,
        )

    def register_confirmation_event(self, event) -> None:
        """Record an authenticated semantic confirmation event (R0-A)."""
        self.confirmation_ledger.record(event)

    def confirmation_events(self) -> list[dict[str, Any]]:
        return self.confirmation_ledger.export()

    def register_semantic_approval(self, decision) -> None:
        """Persist a semantic admission decision bound to the task (R0-C)."""
        self.semantic_approvals[decision.decision_id] = decision.model_dump(mode="json")
        approvals = self.task.constraints.setdefault("semantic_admissions", {})
        if isinstance(approvals, dict):
            approvals[decision.decision_id] = decision.model_dump(mode="json")
        self._persist()

    def get_semantic_approval(self, decision_id: str) -> dict[str, Any] | None:
        """Return a registered admission decision payload, or None.

        Reads through the task constraints so restored sessions keep their
        approvals; unknown ids fail closed.
        """
        if decision_id in self.semantic_approvals:
            return self.semantic_approvals[decision_id]
        approvals = self.task.constraints.get("semantic_admissions") if self.task else None
        if isinstance(approvals, dict):
            return approvals.get(decision_id)
        return None

    def persist_pending_clarification(
        self,
        clarification,
        *,
        question: str,
        dataset_id: str,
        schema_hash: str,
        content_hash: str,
        known_columns: list[str],
    ) -> None:
        """Persist a pending semantic clarification for the confirmation API."""
        import json

        payload = {
            "question": question,
            "dataset_id": dataset_id,
            "schema_hash": schema_hash,
            "content_hash": content_hash,
            "known_columns": known_columns,
            "questions": list(clarification.questions),
            "candidates": clarification.candidates,
        }
        path = self.workspace_dir / ".semantic_clarification.json"
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
        )

    def load_pending_clarification(self) -> dict[str, Any] | None:
        import json

        path = self.workspace_dir / ".semantic_clarification.json"
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:  # noqa: BLE001 - corrupted clarification fails closed
            return None

    def workspace_confirmation_events(self) -> list[dict[str, Any]]:
        """Confirmation events recorded through the session confirmation API."""
        from langgraph_langchain.analysis_intelligence.confirmation import (
            load_workspace_events,
        )

        return load_workspace_events(
            self.workspace_dir / ".confirmation_ledger.json"
        )

    def record_workspace_confirmation_event(self, event) -> None:
        from langgraph_langchain.analysis_intelligence.confirmation import (
            record_workspace_event,
        )

        record_workspace_event(
            self.workspace_dir / ".confirmation_ledger.json", event
        )

    def verify_metric_evidence(self, evidence_id: str) -> dict[str, Any]:
        """Reverse-verify metric evidence references (R0-B, F-03)."""
        from langgraph_langchain.evidence.reverse_verification import (
            verify_metric_evidence as _verify,
        )

        return _verify(self, evidence_id)

    def register_canonical_evidence(
        self,
        evidence: CanonicalEvidence,
        *,
        artifact_ids: Sequence[str] | None = None,
        replace: bool = False,
    ) -> CanonicalEvidence:
        """Register canonical evidence after reference validation.

        Content verification is deferred until the real ExecutionResult has
        been recorded and the output/artifact content can be checked.
        """
        evidence.artifact_ids = list(
            artifact_ids if artifact_ids is not None else evidence.artifact_ids
        )
        return self.evidence_registry.register(evidence, replace=replace)

    def verify_canonical_evidence(self, evidence_id: str) -> CanonicalEvidence:
        """Verify canonical evidence content against Runtime sources."""
        return self.evidence_registry.verify(
            evidence_id,
            content_validator=self._validate_canonical_evidence_content,
        )

    def _validate_canonical_evidence_content(
        self,
        evidence: CanonicalEvidence,
    ) -> list[str]:
        errors: list[str] = []
        execution = self._lookup_execution(evidence.execution_id)
        if execution is None:
            errors.append(f"Execution does not exist: {evidence.execution_id}")
            return errors
        if execution.task_id != evidence.task_id:
            errors.append(
                "Evidence task_id does not match execution "
                f"{evidence.execution_id}"
            )
        if execution.tool_name != evidence.tool_name:
            errors.append(
                "Evidence tool_name does not match execution "
                f"{evidence.execution_id}"
            )

        for asset_id in dict.fromkeys(
            [*evidence.input_asset_ids, *evidence.output_asset_ids]
        ):
            asset = self.assets.get(asset_id)
            if asset is None:
                continue
            restore_state = self._asset_restore_state(asset)
            if restore_state is not None and restore_state != "VERIFIED":
                errors.append(
                    f"Restored asset {asset_id} is not verified: {restore_state}"
                )

        if evidence.evidence_type == "analysis_operation":
            errors.extend(
                self._validate_operation_evidence_content(evidence, execution)
            )
        elif evidence.evidence_type == "sqlite_query":
            errors.extend(
                self._validate_sqlite_evidence_content(evidence, execution)
            )
        else:
            errors.append(
                "Legacy evidence requires an explicit content validator and "
                "cannot be verified from execution metadata alone"
            )
        return errors

    def _validate_operation_evidence_content(
        self,
        evidence: CanonicalEvidence,
        execution,
    ) -> list[str]:
        errors: list[str] = []
        if not evidence.input_asset_ids:
            errors.append("Operation evidence requires input_asset_ids")
        if len(evidence.output_asset_ids) != 1:
            errors.append(
                "Operation evidence requires exactly one output_asset_id"
            )
        if not evidence.artifact_ids:
            errors.append("Operation evidence requires artifact_ids")
        row_count = evidence.numeric_values.get("row_count")
        column_count = evidence.numeric_values.get("column_count")
        if row_count is None:
            errors.append("Operation evidence requires row_count")
        if column_count is None:
            errors.append("Operation evidence requires column_count")

        for asset_id in evidence.output_asset_ids:
            asset = self.assets.get(asset_id)
            if asset is None:
                errors.append(f"Output asset does not exist: {asset_id}")
                continue
            output_execution_id = asset.source_metadata.get("execution_id")
            if output_execution_id != evidence.execution_id:
                errors.append(
                    f"Output asset {asset_id} was not produced by execution "
                    f"{evidence.execution_id}"
                )
            if row_count is not None and asset.schema_snapshot.row_count != int(
                row_count
            ):
                errors.append(
                    f"Output asset row count mismatch for {asset_id}: "
                    f"expected {int(row_count)}, got "
                    f"{asset.schema_snapshot.row_count}"
                )
            if column_count is not None and len(
                asset.schema_snapshot.columns
            ) != int(column_count):
                errors.append(
                    f"Output asset column count mismatch for {asset_id}: "
                    f"expected {int(column_count)}, got "
                    f"{len(asset.schema_snapshot.columns)}"
                )

        for artifact_id in evidence.artifact_ids:
            artifact = self.artifacts.get(artifact_id)
            if artifact is None:
                errors.append(f"Artifact does not exist: {artifact_id}")
                continue
            if artifact.execution_id not in {None, evidence.execution_id}:
                errors.append(
                    f"Artifact {artifact_id} does not belong to execution "
                    f"{evidence.execution_id}"
                )
            artifact_path = Path(artifact.path)
            if not artifact_path.is_file():
                errors.append(f"Artifact file does not exist: {artifact_id}")
        return errors

    def _validate_sqlite_evidence_content(
        self,
        evidence: CanonicalEvidence,
        execution,
    ) -> list[str]:
        errors: list[str] = []
        if not evidence.input_asset_ids:
            errors.append("SQLite evidence requires input_asset_ids")
        if len(evidence.output_asset_ids) != 1:
            errors.append(
                "SQLite evidence requires exactly one output_asset_id"
            )
        query_fingerprint = evidence.source_metadata.get("query_fingerprint")
        if not query_fingerprint:
            errors.append("SQLite evidence requires query_fingerprint")
        source_asset_id = evidence.source_metadata.get("source_asset_id")
        if not source_asset_id:
            errors.append("SQLite evidence requires source_asset_id")
        elif source_asset_id not in evidence.input_asset_ids:
            errors.append(
                "SQLite source_asset_id is not listed in input_asset_ids"
            )

        returned_rows = evidence.numeric_values.get("returned_row_count")
        if returned_rows is None:
            errors.append("SQLite evidence requires returned_row_count")

        for asset_id in evidence.output_asset_ids:
            asset = self.assets.get(asset_id)
            if asset is None:
                errors.append(f"Output asset does not exist: {asset_id}")
                continue
            if asset.source_type != "sqlite":
                errors.append(
                    f"Output asset {asset_id} is not a SQLite query result"
                )
            if asset.location is not None:
                errors.append(
                    f"SQLite output asset {asset_id} must not expose a file path"
                )
            output_execution_id = asset.source_metadata.get("execution_id")
            if output_execution_id != evidence.execution_id:
                errors.append(
                    f"Output asset {asset_id} was not produced by execution "
                    f"{evidence.execution_id}"
                )
            evidence_content_hash = evidence.source_metadata.get("content_hash")
            if (
                evidence_content_hash is not None
                and asset.content_hash != evidence_content_hash
            ):
                errors.append(
                    f"SQLite output asset {asset_id} content hash does not "
                    "match evidence provenance"
                )
            snapshot_payload = asset.source_metadata.get("snapshot_reference")
            if not isinstance(snapshot_payload, dict):
                errors.append(
                    f"SQLite output asset {asset_id} has no snapshot_reference"
                )
                continue
            snapshot_id = snapshot_payload.get("snapshot_id")
            snapshot_hash = snapshot_payload.get("snapshot_hash")
            actual_rows = snapshot_payload.get("row_count")
            if not snapshot_id:
                errors.append(
                    f"SQLite snapshot for {asset_id} has no snapshot_id"
                )
            if not snapshot_hash:
                errors.append(
                    f"SQLite snapshot for {asset_id} has no snapshot_hash"
                )
            if actual_rows is None:
                errors.append(
                    f"SQLite snapshot for {asset_id} has no row_count"
                )
            elif returned_rows is not None and int(actual_rows) != int(
                returned_rows
            ):
                errors.append(
                    f"SQLite result row count mismatch for {asset_id}: "
                    f"expected {int(returned_rows)}, got {actual_rows}"
                )
            if returned_rows is not None and asset.schema_snapshot.row_count != int(
                returned_rows
            ):
                errors.append(
                    f"SQLite output asset row count mismatch for {asset_id}: "
                    f"expected {int(returned_rows)}, got "
                    f"{asset.schema_snapshot.row_count}"
                )

        for artifact_id in evidence.artifact_ids:
            artifact = self.artifacts.get(artifact_id)
            if artifact is None:
                errors.append(f"Artifact does not exist: {artifact_id}")
                continue
            if artifact.execution_id not in {None, evidence.execution_id}:
                errors.append(
                    f"Artifact {artifact_id} does not belong to execution "
                    f"{evidence.execution_id}"
                )
            artifact_path = Path(artifact.path)
            if not artifact_path.is_file():
                errors.append(f"Artifact file does not exist: {artifact_id}")
        return errors

    def _verify_canonical_evidence_for_execution(
        self,
        execution_id: str,
    ) -> None:
        for evidence in self.evidence_registry.list(
            execution_id=execution_id,
            statuses={"reference_validated", "unverified"},
        ):
            try:
                self.verify_canonical_evidence(evidence.evidence_id)
            except Exception as exc:
                logger.warning(
                    "canonical_evidence_content_validation_failed "
                    "execution_id=%s evidence_id=%s error=%s",
                    execution_id,
                    evidence.evidence_id,
                    exc,
                )

    def register_artifact(
        self,
        path: Path,
        *,
        created_by_tool: Optional[str] = None,
        execution_id: Optional[str] = None,
        step_id: Optional[str] = None,
        input_asset_ids: Optional[list[str]] = None,
        artifact_type: Optional[str] = None,
    ) -> RuntimeArtifact:
        resolved = path.resolve()
        relative = resolved.relative_to(self.workspace_dir.parent)
        inferred_type = artifact_type or _ARTIFACT_TYPES.get(resolved.suffix.lower(), "file")
        artifact = RuntimeArtifact(
            artifact_type=inferred_type,
            name=resolved.name,
            path=str(resolved),
            relative_path=str(relative),
            url=f"/workspace/files/{relative}",
            execution_id=execution_id,
            step_id=step_id,
            input_asset_ids=list(input_asset_ids or self.task.input_asset_ids),
            created_by_tool=created_by_tool,
            content_hash=hash_file(resolved) if resolved.is_file() else None,
        )
        self.artifacts[artifact.artifact_id] = artifact
        self._persist()
        return artifact

    def record_execution(
        self,
        *,
        tool_name: str,
        status: str,
        code_or_query: Optional[str] = None,
        input_asset_ids: Optional[list[str]] = None,
        output_artifact_ids: Optional[list[str]] = None,
        stdout_preview: str = "",
        error: Optional[dict] = None,
        duration_ms: float = 0.0,
        execution_id: Optional[str] = None,
        step_id: Optional[str] = None,
        task_id: Optional[str] = None,
    ) -> ExecutionResult:
        result = ExecutionResult(
            execution_id=execution_id or new_id("exec"),
            run_id=self.run.run_id,
            task_id=task_id or step_id or self.task.task_id,
            step_id=step_id,
            tool_name=tool_name,
            status=status,
            code_or_query=code_or_query,
            input_asset_ids=list(input_asset_ids or self.task.input_asset_ids),
            output_artifact_ids=list(output_artifact_ids or []),
            stdout_preview=stdout_preview[:3000],
            error=error,
            duration_ms=max(0.0, float(duration_ms)),
        )
        self.executions.append(result)
        self.run.updated_at = utc_now()
        self._persist()
        return result

    def initialize_plan(
        self,
        plan: AnalysisPlan,
        *,
        max_running_tasks: int = 1,
        argument_defaults_by_method: Optional[dict[str, dict[str, Any]]] = None,
        execution_tools: Optional[Mapping[str, Any]] = None,
    ) -> TaskScheduler:
        """Validate and adopt an approved plan for Runtime execution."""
        if max_running_tasks < 1:
            raise ValueError("max_running_tasks must be at least 1")
        if not plan.steps:
            raise ValueError("Plan has no steps")

        from langgraph_langchain.tools.registry import registry

        tool_names = (
            list(execution_tools)
            if execution_tools is not None
            else registry.get_tool_names()
        )
        tool_schemas = {
            name: tool.args_schema
            for name, tool in (execution_tools or {}).items()
            if hasattr(tool, "args_schema")
        }
        # v3 §7.3: physical/logical typing happens inside validate_runtime_plan;
        # a raw validate_plan() call on the untyped plan would reject logical
        # output references as unknown input assets.
        errors = validate_runtime_plan(
            plan,
            available_methods=tool_names,
            available_asset_ids=self.assets,
            tool_schemas=tool_schemas,
            require_known_methods=execution_tools is not None,
        )
        if errors:
            raise PlanExecutionValidationError(errors)

        self.plan = plan.model_copy(deep=True)
        self.run.plan = self.plan.model_dump(mode="json")
        self.run.plan_version = self.plan.version
        self.run.plan_status = "active"
        self.run.steps = [
            item.model_copy(deep=True) for item in self.plan.steps
        ]
        self.run.current_step_id = None
        self.run.status = "running"
        self.run.plan_status = "active"
        self.run.updated_at = utc_now()
        self.status = "running"
        self.scheduler = TaskScheduler.from_plan(
            self.plan,
            session_id=self.session_id,
            max_running_tasks=max_running_tasks,
            argument_defaults_by_method=argument_defaults_by_method,
        )
        self._persist()
        return self.scheduler

    def attach_runner(self, runner: TaskRunner) -> TaskRunner:
        """Attach a runner whose scheduler is owned by this Runtime."""
        if self.scheduler is None:
            raise RuntimeError("Call initialize_plan before attaching a runner")
        if runner.scheduler is not self.scheduler:
            raise ValueError("Runner scheduler does not belong to this Runtime")
        self.executor = getattr(runner, "executor", None)
        self.runner = runner
        return runner

    def configure_executor(
        self,
        executor: TaskExecutor,
        *,
        verifier=None,
        evidence_factory=None,
        verification_policy=None,
    ) -> TaskRunner:
        """Attach an executor and create the Runtime-owned task runner."""
        if self.scheduler is None:
            raise RuntimeError("Call initialize_plan before configuring an executor")

        effective_verifier = verifier
        if verification_policy is not None:
            base_verifier = verifier

            def policy_verifier(result):
                task = self.scheduler.get_task(result.task_id)
                checks = list(
                    verification_policy.verify(
                        task,
                        result,
                        artifacts=self.artifacts,
                        workspace_dir=self.workspace_dir,
                    )
                )
                if base_verifier is not None:
                    checks.extend(base_verifier(result))
                return checks

            effective_verifier = policy_verifier

        runner = TaskRunner(
            scheduler=self.scheduler,
            executor=executor,
            verifier=effective_verifier,
            evidence_factory=evidence_factory,
        )
        return self.attach_runner(runner)

    @property
    def verification_results(self) -> list[VerificationResult]:
        """Compatibility alias for Runtime V6's canonical verification collection."""
        return self.verifications

    def build_execution_controller(
        self,
        *,
        structured_executor=None,
        react_executor=None,
        python_executor=None,
        on_task_start=None,
        on_task_finish=None,
        skill_retriever=None,
        verifier=None,
        evidence_factory=None,
        verification_policy=None,
        call_budget=None,
    ):
        """Build the V6 controller around this Runtime-owned scheduler."""
        from langgraph_langchain.runtime.graph import RuntimeV2Controller

        if self.plan is None or self.scheduler is None:
            raise RuntimeError("Call initialize_plan before building an execution controller")

        executor = TaskExecutor(
            structured=structured_executor,
            react=react_executor,
            python=python_executor,
            call_budget=call_budget,
        )
        self.configure_executor(
            executor,
            verifier=verifier,
            evidence_factory=evidence_factory,
            verification_policy=verification_policy,
        )
        controller = RuntimeV2Controller(
            scheduler=self.scheduler,
            runner=self.runner,
            run_id=self.run.run_id,
            session_id=self.session_id,
            on_task_start=on_task_start,
            on_task_finish=on_task_finish,
            skill_retriever=skill_retriever,
            analysis_runtime=self,
        )
        self.controller = controller
        return controller

    def execute_all(
        self,
        *,
        max_steps: Optional[int] = None,
        stop_on_failure: bool = True,
    ) -> list[ExecutionResult]:
        """Execute the Runtime-owned plan until completion or an owner-visible stop."""
        if self.runner is None or self.scheduler is None:
            raise RuntimeError("Runtime has no runner; call build_execution_controller first")
        if max_steps is not None and max_steps < 1:
            raise ValueError("max_steps must be at least 1")

        results: list[ExecutionResult] = []
        remaining = max_steps
        while remaining is None or remaining > 0:
            result = self.execute_next_task()
            if result is None:
                break
            results.append(result)
            if remaining is not None:
                remaining -= 1
            if stop_on_failure and result.status == "failed":
                break
        return results

    def next_task(self):
        if self.scheduler is None:
            raise RuntimeError("Runtime has no scheduler")
        task = self.scheduler.next_task()
        if task is not None:
            self._sync_runtime_step_from_task(task)
        self.status = "running" if task is not None else self.status
        return task

    def start_task(self, task_id: str):
        if self.scheduler is None:
            raise RuntimeError("Runtime has no scheduler")
        task = self.scheduler.get_task(task_id)
        self.scheduler.mark_running(task_id)
        self._sync_runtime_step_from_task(task)
        self.run.current_step_id = task_id
        self.status = "running"
        self.run.status = "running"
        self.run.updated_at = utc_now()
        self._persist()
        return task

    def complete_task(self, task_id: str):
        if self.scheduler is None:
            raise RuntimeError("Runtime has no scheduler")
        task = self.scheduler.get_task(task_id)
        self.scheduler.mark_succeeded(task_id)
        self._sync_runtime_step_from_task(task)
        if self.run.current_step_id == task_id:
            self.run.current_step_id = None
        self.run.updated_at = utc_now()
        self._persist()
        return task

    def fail_task(self, task_id: str, *, error: Optional[str] = None):
        if self.scheduler is None:
            raise RuntimeError("Runtime has no scheduler")
        task = self.scheduler.get_task(task_id)
        self.scheduler.mark_failed(task_id, error=error)
        self._sync_runtime_step_from_task(task)
        self.failures.append(
            {
                "task_id": task_id,
                "error": error or "Task failed",
                "created_at": utc_now(),
            }
        )
        self.status = "failed"
        self.run.status = "failed"
        self.run.updated_at = utc_now()
        self._persist()
        return task

    def resolve_arguments(self, task) -> dict[str, Any]:
        arguments = task.constraints.get("arguments")
        return dict(arguments) if isinstance(arguments, dict) else {}

    def _dependency_closure(self, task_ids: Sequence[str]) -> set[str]:
        steps_by_id = {step.step_id: step for step in self.run.steps}
        closure: set[str] = set()
        stack = list(task_ids or [])
        while stack:
            step_id = stack.pop()
            if step_id in closure:
                continue
            closure.add(step_id)
            step = steps_by_id.get(step_id)
            if step is not None:
                stack.extend(step.depends_on)
        return closure

    def _step_succeeded(self, step_id: str) -> bool:
        step = next(
            (item for item in self.run.steps if item.step_id == step_id),
            None,
        )
        return step is not None and step.status == "succeeded"

    def _rewrite_parameters_json(self, raw: str, resolve_reference) -> str:
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return raw
        if not isinstance(parsed, dict):
            return raw
        changed = False
        for key, value in list(parsed.items()):
            if isinstance(value, str):
                new_value = resolve_reference(value)
                if new_value != value:
                    parsed[key] = new_value
                    changed = True
        if not changed:
            return raw
        return json.dumps(parsed, ensure_ascii=False, sort_keys=True)

    def _resolve_task_inputs(self, task):
        """Resolve physical and logical inputs for one task (v3 §7.1/§7.2)."""
        from langgraph_langchain.execution.task_models import ResolvedTaskInputs

        known_step_ids = {step.step_id for step in self.run.steps}
        registered_asset_ids = set(self.assets.keys())
        resolved = ResolvedTaskInputs(asset_ids=[], logical_refs=[])
        seen: set[str] = set()

        def add_asset(asset_id: str) -> None:
            if asset_id and asset_id not in seen:
                seen.add(asset_id)
                resolved.asset_ids.append(asset_id)

        closure = self._dependency_closure(task.depends_on)

        def resolve_reference(reference: str) -> str:
            kind = classify_input_reference(
                reference, known_step_ids, registered_asset_ids
            )
            if kind != "logical_ref":
                return reference
            step_id, output_name = parse_logical_reference(reference)
            if (
                step_id != task.plan_step_id
                and step_id not in closure
                and not self._step_succeeded(step_id)
            ):
                raise BindingResolutionError(
                    f"Logical reference '{reference}' does not point to a "
                    f"dependency of task '{task.task_id}'"
                )
            try:
                binding = self.output_bindings.resolve(
                    run_id=self.run.run_id,
                    step_id=step_id,
                    output_name=output_name,
                    attempt=self.run.attempt,
                )
            except OutputBindingNotFoundError as exc:
                raise BindingResolutionError(
                    f"Missing output binding for logical reference "
                    f"'{reference}': {exc}"
                ) from exc
            resolved.logical_refs.append(
                ResolvedLogicalRef(
                    reference=reference,
                    step_id=step_id,
                    output_name=output_name,
                    binding=binding,
                )
            )
            if binding.asset_id not in seen:
                seen.add(binding.asset_id)
                resolved.asset_ids.append(binding.asset_id)
            return binding.asset_id

        declared_physical: list[str] = []
        declared_logical: list[str] = []
        for item in task.required_inputs:
            kind = classify_input_reference(
                item, known_step_ids, registered_asset_ids
            )
            if kind == "logical_ref":
                declared_logical.append(item)
            else:
                declared_physical.append(item)

        # B11.2.1.1 lineage rule: a step that declares its own inputs consumes
        # only those (plus resolved upstream outputs).  Run-level initial
        # assets are inherited only when the step declares no inputs at all
        # (legacy single-step compatibility).
        seeds = (
            declared_physical
            if (declared_physical or declared_logical)
            else list(task.input_asset_ids)
        )
        for asset_id in seeds:
            add_asset(asset_id)
        for reference in declared_logical:
            resolve_reference(reference)

        arguments = self.resolve_arguments(task)
        rewritten: dict[str, Any] = {}
        for key, value in arguments.items():
            if key == "parameters_json" and isinstance(value, str):
                # parameters_json is itself a string; it must be handled before
                # the generic string branch or the JSON-internal logical
                # references would never be rewritten (B11.2.1.1 P1-1).
                rewritten[key] = self._rewrite_parameters_json(
                    value, resolve_reference
                )
            elif isinstance(value, str):
                rewritten[key] = resolve_reference(value)
            else:
                rewritten[key] = value
        return resolved, rewritten

    def build_execution_request(self, task):
        from langgraph_langchain.execution.task_models import TaskExecutionRequest

        namespace = dict(self.execution_namespace)
        metadata: dict[str, Any] = {}
        resolved_inputs, arguments = self._resolve_task_inputs(task)
        input_asset_ids = list(resolved_inputs.asset_ids)
        if input_asset_ids:
            try:
                if "runtime_inputs" in namespace or "runtime_input_metadata" in namespace:
                    raise AssetInputConflictError(
                        "runtime_inputs namespace keys are reserved for resolved assets"
                    )
                resolved = self.asset_resolver.resolve_many(input_asset_ids)
                namespace["runtime_inputs"] = {
                    asset_id: resolved.dataframe
                    for asset_id, resolved in resolved.items()
                }
                namespace["runtime_input_metadata"] = {
                    asset_id: resolved.provenance
                    for asset_id, resolved in resolved.items()
                }
            except AssetResolutionError as exc:
                namespace.pop("runtime_inputs", None)
                namespace.pop("runtime_input_metadata", None)
                metadata["asset_resolution_error"] = {
                    "type": type(exc).__name__,
                    "message": str(exc),
                }

        return TaskExecutionRequest(
            task=task,
            run_id=self.run.run_id,
            execution_id=new_id("exec"),
            resolved_inputs=resolved_inputs,
            arguments=arguments,
            code=task.constraints.get("code"),
            namespace=namespace,
            workspace_dir=str(self.workspace_dir),
            source_path=task.constraints.get("source_path"),
            timeout_seconds=float(task.constraints.get("timeout_seconds", 60.0)),
            max_output_chars=int(task.constraints.get("max_output_chars", 3000)),
            metadata=metadata,
        )

    def _fail_running_task_for_binding(self, exc: BindingResolutionError):
        """Fail the running task when logical input resolution fails (v3 §7.1).

        The tool is never executed; dependents are skipped; a failed
        ExecutionResult is recorded for lineage.
        """
        running = [
            task for task in self.scheduler.tasks if task.status == "running"
        ]
        if not running:
            raise exc
        task = running[0]
        self.scheduler.mark_failed(task.task_id, error=str(exc))
        self.scheduler.skip_dependents(task.task_id)
        result = ExecutionResult(
            run_id=self.run.run_id,
            task_id=task.task_id,
            step_id=task.plan_step_id,
            tool_name=task.method or task.task_type,
            status="failed",
            input_asset_ids=list(task.input_asset_ids),
            error={"type": "BindingResolutionError", "message": str(exc)},
        )
        self.executions.append(result.model_copy(deep=True))
        self.failures.append(
            {
                "task_id": task.task_id,
                "error": str(exc),
                "execution_id": result.execution_id,
                "created_at": utc_now(),
            }
        )
        self.status = "failed"
        self.run.status = "failed"
        self._sync_runtime_step_from_task(task)
        self._sync_runtime_step_from_task(result)
        return result

    def execute_next_task(self, *, request_factory=None):
        """Execute one scheduler-ready task and record its full V2 lineage."""
        if self.runner is None or self.scheduler is None:
            raise RuntimeError("Runtime has no runner; call configure_executor first")

        try:
            step = self.runner.execute_next(
                run_id=self.run.run_id,
                request_factory=request_factory or self.build_execution_request,
            )
        except BindingResolutionError as exc:
            result = self._fail_running_task_for_binding(exc)
            self.run.updated_at = utc_now()
            self._persist()
            return result
        result = step.result
        if result is not None:
            adjudicated = self.record_execution_result(result)
            task = self.scheduler.get_task(adjudicated.task_id)
            if adjudicated.status == "failed" and task.status == "succeeded":
                message = (
                    adjudicated.error.get("message")
                    if isinstance(adjudicated.error, dict)
                    and adjudicated.error.get("message")
                    else "Output binding adjudication failed"
                )
                self.scheduler.demote_to_failed(adjudicated.task_id, error=message)
                self.scheduler.skip_dependents(adjudicated.task_id)
            self._sync_runtime_step_from_task(task)
            if adjudicated.status == "failed":
                self.status = "failed"
                self.run.status = "failed"
            elif all(
                task.status in {"succeeded", "failed", "skipped", "cancelled"}
                for task in self.scheduler.tasks
            ):
                self.status = "completed"
                self.run.status = "completed"
        elif step.action == "completed":
            self.status = "completed"
            self.run.status = "completed"
        elif step.action == "failed":
            self.status = "failed"
            self.run.status = "failed"
        self.run.updated_at = utc_now()
        self._persist()
        return result

    def record_task_evaluation(
        self,
        result: ExecutionResult,
        *,
        persist: bool = True,
    ) -> TaskEvaluation:
        """Evaluate one execution and update durable Runtime learning memory."""
        evaluation = build_task_evaluation(self, result)
        for index, item in enumerate(self.evaluations):
            if item.task_id == evaluation.task_id or item.execution_id == evaluation.execution_id:
                self.evaluations[index] = evaluation
                break
        else:
            self.evaluations.append(evaluation)
        self.learning_memory.record_evaluations([evaluation])
        if persist:
            self._persist()
        return evaluation

    def learning_summary(self) -> LearningSnapshot:
        """Return the durable learning snapshot for this session."""
        return self.learning_memory.snapshot()

    def record_execution_result(self, result: ExecutionResult) -> ExecutionResult:
        """Record one V2 result, plus verification and evidence lineage."""
        if not result.task_id:
            raise ValueError("ExecutionResult is missing task_id")

        existing = next(
            (
                item
                for item in self.executions
                if item.execution_id == result.execution_id
            ),
            None,
        )
        # Legacy tools record their own execution id before the executor result
        # arrives; canonical results are matched by id only so a second
        # execution of the same step is never conflated with the first (v3 §5.2).
        legacy_record = None
        if existing is None and result.step_id:
            legacy_record = next(
                (
                    item
                    for item in self.executions
                    if item.step_id == result.step_id
                    and item.tool_name == result.tool_name
                ),
                None,
            )
        mismatched = False
        if legacy_record is not None and result.execution_id_source == "canonical":
            # v3 §5.2: canonical ids are validated, never adopted.
            mismatched = True
            result.status = "failed"
            result.error = {
                "type": "ExecutionIdMismatch",
                "message": (
                    "Tool recorded execution "
                    f"{legacy_record.execution_id} but the executor result carries "
                    f"canonical execution {result.execution_id}"
                ),
            }
        elif legacy_record is not None:
            existing = legacy_record
            # Structured tools may already record the concrete execution via
            # SessionExecutionRecorder.  Legacy tools without canonical id
            # injection keep the adoption path (logged, v3 §5.2 rule 4).
            actual_execution_id = existing.execution_id
            result.execution_id = actual_execution_id
            for verification in result.verification_results:
                verification.execution_id = actual_execution_id
            if result.evidence is not None:
                source_ids = list(
                    dict.fromkeys(
                        [actual_execution_id, *(result.evidence.source_execution_ids or [])]
                    )
                )
                result.evidence.source_execution_ids = source_ids
        # Link artifacts registered by PythonTaskExecutor even when the exact
        # execution ID was not known before the ExecutionResult was built.
        artifact_ids = list(result.output_artifact_ids)
        for artifact_id in artifact_ids:
            artifact = self.artifacts.get(artifact_id)
            if artifact is not None and not artifact.execution_id:
                artifact.execution_id = result.execution_id

        if existing is not None and not mismatched:
            # Reconcile artifacts registered directly by the wrapped tool.
            for artifact_id, artifact in self.artifacts.items():
                if artifact.execution_id == existing.execution_id:
                    artifact_ids.append(artifact_id)

            # Ensure each reconciled artifact has at least an existence check.
            from langgraph_langchain.verification import verify_artifact_existence

            existing_verification_ids = {
                item.artifact_id for item in result.verification_results
            }
            for artifact_id in dict.fromkeys(artifact_ids):
                artifact = self.artifacts.get(artifact_id)
                if artifact is None:
                    continue
                if artifact_id not in existing_verification_ids:
                    result.verification_results.append(
                        verify_artifact_existence(
                            artifact,
                            workspace_dir=self.workspace_dir,
                            context={
                                "run_id": result.run_id,
                                "task_id": result.task_id,
                                "step_id": result.step_id,
                                "execution_id": existing.execution_id,
                                "artifact_id": artifact_id,
                            },
                        )
                    )
            result.output_artifact_ids = list(dict.fromkeys(artifact_ids))

        # Output binding adjudication (v3 §5.4): single Runtime-side write
        # point, all-or-nothing; may flip a succeeded result to failed.
        self._adjudicate_output_bindings(result)

        if existing is None or mismatched:
            # Keep the tool-side record and append the adjudicated result when
            # the canonical execution id differs (v3 §5.6 audit trail).
            self.executions.append(result.model_copy(deep=True))
        else:
            index = self.executions.index(existing)
            self.executions[index] = result.model_copy(deep=True)

        for verification in result.verification_results:
            self.record_verification(verification)

        if result.evidence is not None:
            self.record_evidence(result.evidence)

        if result.status == "failed":
            failure_payload = {
                "task_id": result.task_id,
                "error": (
                    result.error.get("message")
                    if isinstance(result.error, dict) and result.error.get("message")
                    else "Task execution failed"
                ),
                "execution_id": result.execution_id,
                "created_at": utc_now(),
            }
            failure_index = next(
                (
                    index
                    for index, item in enumerate(self.failures)
                    if item.get("task_id") == result.task_id
                ),
                None,
            )
            if failure_index is None:
                self.failures.append(failure_payload)
            else:
                self.failures[failure_index] = failure_payload

        task = self.scheduler.get_task(result.task_id) if self.scheduler else None
        if task is not None:
            self._sync_runtime_step_from_task(task)

        # The execution result is the final authority for terminal step state;
        # apply it after scheduler sync so replay/direct recording works too.
        result_like = type(
            "ResultStatusView",
            (),
            {"task_id": result.task_id, "status": result.status, "error": result.error},
        )()
        self._sync_runtime_step_from_task(result_like)

        self.record_task_evaluation(result, persist=False)

        self._verify_canonical_evidence_for_execution(result.execution_id)

        self.run.updated_at = utc_now()
        self._persist()
        return result

    def _fail_output_contract(
        self,
        result: ExecutionResult,
        error_type: str,
        message: str,
    ) -> None:
        """Flip a succeeded result to failed on an output contract violation.

        Tool Recorder records stay untouched (v3 §5.6); no binding is written.
        """
        result.status = "failed"
        result.error = {"type": error_type, "message": message}

    def _adjudicate_output_bindings(self, result: ExecutionResult) -> None:
        """Validate output mappings and register bindings (v3 §5.4).

        All-or-nothing: bindings are written only when every check passes;
        any violation flips the result to failed without partial bindings.
        """
        if result.status != "succeeded":
            return
        if not result.step_id:
            return
        step = next(
            (item for item in self.run.steps if item.step_id == result.step_id),
            None,
        )
        if step is None:
            return
        expected_outputs = list(step.expected_outputs)
        outputs = list(result.output_assets)
        unnamed = [item for item in outputs if not item.output_name]
        if unnamed:
            if len(outputs) == 1 and len(expected_outputs) == 1:
                outputs = [
                    ExecutionOutputAsset(
                        output_name=expected_outputs[0],
                        asset_id=unnamed[0].asset_id,
                    )
                ]
            else:
                self._fail_output_contract(
                    result,
                    "UnnamedMultiOutput",
                    "Tool returned unnamed outputs without exactly one "
                    "expected output name",
                )
                return
        if not outputs and (step.method or "") == "load_data":
            candidates = [
                asset
                for asset in self.assets.values()
                if (asset.source_metadata or {}).get("execution_id")
                == result.execution_id
            ]
            if not candidates:
                # Dedup reuse (v3 §8.1): load_data may re-read a file already
                # registered at session init; register_dataframe() then returns
                # the existing asset whose metadata predates execution ids.
                # The binding still points at the reused asset with the
                # current execution id.
                candidates = [
                    asset
                    for asset in self.assets.values()
                    if not (asset.source_metadata or {}).get("execution_id")
                ]
            if len(candidates) == 1 and len(expected_outputs) == 1:
                outputs = [
                    ExecutionOutputAsset(
                        output_name=expected_outputs[0],
                        asset_id=candidates[0].asset_id,
                    )
                ]
            else:
                self._fail_output_contract(
                    result,
                    "AmbiguousOutputAsset",
                    f"Expected exactly one execution-linked output asset for "
                    f"step '{step.step_id}', found {len(candidates)}",
                )
                return
        if not outputs:
            # No declared data outputs (e.g. report/finding tools).
            return
        names = [item.output_name for item in outputs]
        if len(names) != len(set(names)):
            self._fail_output_contract(
                result,
                "DuplicateOutputName",
                "Tool returned duplicate output names",
            )
            return
        for item in outputs:
            if item.output_name not in expected_outputs:
                self._fail_output_contract(
                    result,
                    "UnknownOutputName",
                    f"Output '{item.output_name}' is not declared in "
                    f"expected_outputs of step '{step.step_id}'",
                )
                return
            asset = self.assets.get(item.asset_id)
            if asset is None:
                self._fail_output_contract(
                    result,
                    "UnregisteredOutputAsset",
                    f"Output asset '{item.asset_id}' is not registered",
                )
                return
            metadata_execution_id = (asset.source_metadata or {}).get(
                "execution_id"
            )
            if (
                metadata_execution_id
                and metadata_execution_id != result.execution_id
                and asset.source_type != "sqlite"
            ):
                self._fail_output_contract(
                    result,
                    "ProvenanceMismatch",
                    f"Output asset '{item.asset_id}' was produced by execution "
                    f"{metadata_execution_id}, not {result.execution_id}",
                )
                return
        bindings = [
            OutputAssetBinding(
                run_id=self.run.run_id,
                step_id=step.step_id,
                output_name=item.output_name,
                asset_id=item.asset_id,
                execution_id=result.execution_id,
                attempt=self.run.attempt,
            )
            for item in outputs
        ]
        try:
            self.output_bindings.register_many(bindings)
        except OutputBindingConflictError as exc:
            self._fail_output_contract(
                result, "BindingRegistrationFailed", str(exc)
            )

    def record_verification_results(
        self,
        results,
    ) -> list[VerificationResult]:
        """Record a batch of verification results and return the canonical copies."""
        return [self.record_verification(item) for item in results]

    def record_verification(self, verification: VerificationResult) -> VerificationResult:
        for index, item in enumerate(self.verifications):
            if item.verification_id == verification.verification_id:
                self.verifications[index] = verification.model_copy(deep=True)
                return self.verifications[index]
        self.verifications.append(verification.model_copy(deep=True))
        return verification

    def record_evidence(self, evidence: EvidenceItem) -> EvidenceItem:
        for index, item in enumerate(self.evidence):
            if item.evidence_id == evidence.evidence_id:
                self.evidence[index] = evidence.model_copy(deep=True)
                return self.evidence[index]
        self.evidence.append(evidence.model_copy(deep=True))
        return evidence

    def _sync_runtime_step_from_task(self, task) -> None:
        status_map = {
            "pending": "pending",
            "running": "running",
            "succeeded": "succeeded",
            "failed": "failed",
            "skipped": "skipped",
            "cancelled": "skipped",
        }
        step = next(
            (item for item in self.run.steps if item.step_id == task.task_id),
            None,
        )
        if step is None:
            return
        mapped_status = status_map.get(task.status, step.status)
        if step.status != mapped_status:
            step.status = mapped_status
            if mapped_status == "running" and step.started_at is None:
                step.started_at = utc_now()
            if mapped_status in {"succeeded", "failed", "skipped"}:
                step.completed_at = utc_now()
        if mapped_status == "failed":
            step.error = getattr(task, "error", None)
        if self.run.current_step_id == task.task_id and task.status not in {
            "pending",
            "running",
        }:
            self.run.current_step_id = None
        self._sync_plan_steps()

    def record_verified_finding(self, finding) -> dict[str, Any]:
        """Persist a finding only after checking its complete V7 provenance."""
        from langgraph_langchain.runtime.finding_builder import FindingBuilder

        finding = (
            Finding.model_validate(finding)
            if not isinstance(finding, Finding) and isinstance(finding, dict)
            else finding
        )
        errors = FindingBuilder(self).validate_finding(finding)
        if errors:
            raise FindingProvenanceError(errors)
        return self.record_finding(finding)

    def record_finding(self, finding) -> dict[str, Any]:
        """Persist one structured finding as part of the authoritative run snapshot."""
        payload = finding.model_dump(mode="json") if hasattr(finding, "model_dump") else dict(finding)
        finding_id = payload.get("finding_id")
        if not finding_id:
            raise ValueError("Finding is missing finding_id")
        for index, existing in enumerate(self.findings):
            if existing.get("finding_id") == finding_id:
                self.findings[index] = payload
                self._persist()
                return payload
        self.findings.append(payload)
        self._persist()
        return payload

    def record_metric_definition(self, metric_definition) -> dict[str, Any]:
        payload = (
            metric_definition.model_dump(mode="json")
            if hasattr(metric_definition, "model_dump") else dict(metric_definition)
        )
        metric_name = payload.get("metric_name")
        if not metric_name:
            raise ValueError("Metric definition is missing metric_name")
        for index, existing in enumerate(self.metric_definitions):
            if existing.get("metric_name") == metric_name:
                self.metric_definitions[index] = payload
                self._persist()
                return payload
        self.metric_definitions.append(payload)
        self._persist()
        return payload

    def record_assumption(self, assumption) -> dict[str, Any]:
        payload = assumption.model_dump(mode="json") if hasattr(assumption, "model_dump") else dict(assumption)
        if payload not in self.assumptions:
            self.assumptions.append(payload)
            self._persist()
        return payload

    def propose_default_plan(self, question: str) -> AnalysisPlan:
        from langgraph_langchain.runtime.plans import default_analysis_plan

        plan = default_analysis_plan(question)
        self.run.plan = plan.model_dump(mode="json")
        self.run.plan_version = plan.version
        self.run.plan_status = "active"
        self.run.updated_at = utc_now()
        return plan

    def propose_plan(self, plan: AnalysisPlan) -> AnalysisPlan:
        """Validate and persist a complete plan before execution."""
        from langgraph_langchain.tools.registry import registry

        asset_columns = {
            asset_id: {column.name for column in asset.schema_snapshot.columns}
            for asset_id, asset in self.assets.items()
        }
        # B11.2.1.1 P1-2: Runtime plans must be validated through the typed
        # validator so logical output references are recognized consistently
        # across propose_plan() and initialize_plan().
        errors = validate_runtime_plan(
            plan,
            available_methods=registry.get_tool_names(),
            available_asset_ids=self.assets,
            asset_columns=asset_columns,
        )
        if errors:
            raise ValueError("Plan validation failed: " + "; ".join(errors))
        if any(step.status in {"running", "succeeded", "failed"} for step in self.run.steps):
            raise ValueError("A plan can only be proposed before execution or after pausing")
        plan.version = self.run.plan_version
        self.run.plan = plan.model_dump(mode="json")
        self.run.steps = [item.model_copy(deep=True) for item in plan.steps]
        self.run.plan_confirmation = None
        self.run.plan_status = "awaiting_confirmation" if plan.require_confirmation else "active"
        self.run.status = "awaiting_confirmation" if plan.require_confirmation else "running"
        self.run.updated_at = utc_now()
        self._persist()
        return plan

    def _sync_plan_steps(self) -> None:
        if self.run.plan is not None and self.run.plan.get("strict_execution"):
            self.run.plan["version"] = self.run.plan_version
            self.run.plan["steps"] = [
                item.model_dump(mode="json") for item in self.run.steps
            ]

    def start_step(
        self,
        *,
        objective: str,
        method: str,
        required_inputs: Optional[list[str]] = None,
        expected_outputs: Optional[list[str]] = None,
        depends_on: Optional[list[str]] = None,
    ) -> RuntimePlanStep:
        """Append and start one observable runtime step."""
        now = utc_now()
        step = next(
            (
                item
                for item in self.run.steps
                if item.status == "pending" and item.method == method
            ),
            None,
        )
        if self.run.plan and self.run.plan.get("strict_execution"):
            if step is None:
                raise ValueError(f"Method '{method}' is not present in the approved plan")
            blocked = [
                dependency
                for dependency in step.depends_on
                if not any(
                    item.step_id == dependency and item.status in {"succeeded", "skipped"}
                    for item in self.run.steps
                )
            ]
            if blocked:
                raise ValueError(
                    f"Plan step '{step.step_id}' is waiting for dependencies: "
                    + ", ".join(blocked)
                )
        if step is None:
            step = RuntimePlanStep(
                objective=objective,
                method=method,
                required_inputs=list(required_inputs or self.task.input_asset_ids),
                expected_outputs=list(expected_outputs or []),
                depends_on=list(depends_on or []),
                status="running",
                started_at=now,
            )
            self.run.steps.append(step)
        else:
            step.status = "running"
            step.started_at = now
            step.completed_at = None
            step.error = None
            if not step.required_inputs:
                step.required_inputs = list(required_inputs or self.task.input_asset_ids)
            if not step.expected_outputs:
                step.expected_outputs = list(expected_outputs or [])
        self.run.current_step_id = step.step_id
        self._sync_plan_steps()
        self.run.status = "running"
        self.run.plan_status = "active"
        self.run.updated_at = now
        self._persist()
        return step

    def complete_step(
        self,
        step_id: str,
        *,
        succeeded: bool = True,
        status: Optional[str] = None,
        error: Optional[str] = None,
    ) -> Optional[RuntimePlanStep]:
        """Finish a step idempotently while leaving the run recoverable."""
        step = next((item for item in self.run.steps if item.step_id == step_id), None)
        if step is None:
            return None
        if step.status in {"pending", "running"}:
            resolved_status = status or ("succeeded" if succeeded else "failed")
            if resolved_status not in {"succeeded", "needs_revision", "failed", "skipped"}:
                raise ValueError(f"Unsupported terminal step status: {resolved_status}")
            step.status = resolved_status
            step.completed_at = utc_now()
            step.error = error[:1000] if error else None
        if self.run.current_step_id == step_id:
            self.run.current_step_id = None
        self._sync_plan_steps()
        self.run.updated_at = utc_now()
        self._persist()
        return step

    def set_run_status(self, status: str, *, error: Optional[str] = None) -> None:
        """Persist a run terminal state and close any still-running steps."""
        if status in {"failed", "cancelled"}:
            self.fail_open_steps(error or status, persist=False)
        self.run.status = status
        if status == "completed":
            self.run.plan_status = "completed"
        self.run.current_step_id = None
        self.run.updated_at = utc_now()
        self._persist()

    def pause_plan(self, reason: str, *, require_confirmation: bool = False) -> AnalysisRun:
        """Pause execution at a recoverable boundary and persist the control state."""
        if self.run.status in {"completed", "failed", "cancelled"}:
            raise ValueError(f"Run in status '{self.run.status}' cannot be paused")
        now = utc_now()
        for step in self.run.steps:
            if step.status == "running":
                step.status = "paused"
                step.completed_at = now
        self.run.current_step_id = None
        self.run.pause_reason = reason.strip() or "Paused by user"
        self.run.paused_at = now
        self.run.plan_status = "awaiting_confirmation" if require_confirmation else "paused"
        self.run.status = "awaiting_confirmation" if require_confirmation else "paused"
        self.run.updated_at = now
        self._persist()
        return self.run

    def revise_plan(
        self,
        *,
        steps: list[dict[str, Any]],
        reason: str,
        revised_by: str = "user",
    ) -> AnalysisRun:
        """Replace only unexecuted work and create an immutable plan revision."""
        if self.run.status not in {"paused", "awaiting_confirmation", "failed"}:
            raise ValueError("Plan can only be revised while paused or awaiting confirmation")
        if not reason.strip():
            raise ValueError("Plan revision reason must be non-empty")
        if not steps:
            raise ValueError("Plan revision must contain at least one pending step")

        preserved = [
            item
            for item in self.run.steps
            if item.status not in {"pending", "paused"}
        ]
        revised_steps: list[RuntimePlanStep] = []
        known_ids = {item.step_id for item in preserved}
        for raw in steps:
            step = RuntimePlanStep.model_validate({**raw, "status": "pending"})
            if step.step_id in known_ids:
                raise ValueError(f"Duplicate plan step id: {step.step_id}")
            if step.step_id in step.depends_on:
                raise ValueError(f"Plan step '{step.step_id}' cannot depend on itself")
            unknown = [item for item in step.depends_on if item not in known_ids]
            if unknown:
                raise ValueError(
                    f"Plan step '{step.step_id}' has unknown or forward dependencies: {', '.join(unknown)}"
                )
            known_ids.add(step.step_id)
            revised_steps.append(step)

        self.run.steps = preserved + revised_steps
        self.run.plan_version += 1
        self.run.plan_revisions.append(
            PlanRevision(
                version=self.run.plan_version,
                reason=reason.strip(),
                revised_by=revised_by.strip() or "user",
                steps=[item.model_dump(mode="json") for item in self.run.steps],
            )
        )
        self.run.plan_confirmation = None
        self.run.plan_status = "awaiting_confirmation"
        self.run.status = "awaiting_confirmation"
        self.run.pause_reason = reason.strip()
        self.run.current_step_id = None
        self._sync_plan_steps()
        self.run.updated_at = utc_now()
        self._persist()
        return self.run

    def confirm_plan(
        self,
        *,
        confirmed_by: str = "user",
        note: Optional[str] = None,
    ) -> AnalysisRun:
        if self.run.plan_status != "awaiting_confirmation":
            raise ValueError("Plan is not awaiting confirmation")
        self.run.plan_confirmation = PlanConfirmation(
            version=self.run.plan_version,
            confirmed_by=confirmed_by.strip() or "user",
            note=note.strip() if note else None,
        )
        self.run.plan_status = "confirmed"
        self.run.status = "paused"
        self.run.updated_at = utc_now()
        self._persist()
        return self.run

    def resume_plan(self) -> AnalysisRun:
        if self.run.plan_status == "awaiting_confirmation":
            raise ValueError("Plan must be confirmed before it can resume")
        if self.run.status not in {"paused", "running"}:
            raise ValueError(f"Run in status '{self.run.status}' cannot resume")
        for step in self.run.steps:
            if step.status == "paused":
                step.status = "pending"
                step.started_at = None
                step.completed_at = None
        self.run.plan_status = "active"
        self.run.status = "running"
        self.run.pause_reason = None
        self.run.paused_at = None
        self.run.updated_at = utc_now()
        self._persist()
        return self.run

    def fail_open_steps(self, error: str, *, persist: bool = True) -> None:
        now = utc_now()
        for step in self.run.steps:
            if step.status == "running":
                step.status = "failed"
                step.completed_at = now
                step.error = error[:1000]
        self.run.current_step_id = None
        self.run.updated_at = now
        if persist:
            self._persist()

    def snapshot(self) -> dict:
        return {
            "version": 2,
            "task": self.task.model_dump(mode="json"),
            "run": self.run.model_dump(mode="json"),
            "assets": [asset.model_dump(mode="json") for asset in self.assets.values()],
            "canonical_evidence": [
                item.model_dump(mode="json")
                for item in self.evidence_registry.records()
            ],
            "executions": [item.model_dump(mode="json") for item in self.executions],
            "output_bindings": [
                item.model_dump(mode="json")
                for item in self.output_bindings.list_all()
            ],
            "artifacts": [item.model_dump(mode="json") for item in self.artifacts.values()],
            "findings": list(self.findings),
            "metric_definitions": list(self.metric_definitions),
            "assumptions": list(self.assumptions),
            "verifications": [
                item.model_dump(mode="json") for item in self.verifications
            ],
            "evidence": [
                item.model_dump(mode="json") for item in self.evidence
            ],
            "failures": list(self.failures),
            "evaluations": [
                item.model_dump(mode="json") for item in self.evaluations
            ],
        }

    def _restore(self, question: str, external_context: Optional[dict]) -> bool:
        if not self.state_path.exists():
            return False
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            task = AnalysisTask.model_validate(raw["task"])
            if (
                task.session_id != self.session_id
                or task.question != question
                or _semantic_context_identity(task.external_context)
                != _semantic_context_identity(external_context)
            ):
                return False
            if self.owner_id and task.owner_id and task.owner_id != self.owner_id:
                raise RuntimeError("runtime identity mismatch during restore")
            if self.owner_id and not task.owner_id:
                # Migrate pre-R1 snapshots to the current deployment owner.
                task = task.model_copy(update={"owner_id": self.owner_id})
            self.task = task
            self.run = AnalysisRun.model_validate(raw["run"])
            restored_assets = {
                item["asset_id"]: DataAsset.model_validate(item)
                for item in raw.get("assets", [])
            }
            # Update in place so an existing AssetResolver keeps its mapping view.
            self.assets.clear()
            self.assets.update(restored_assets)
            self._validate_restored_assets(restored_assets)
            self.executions = [
                ExecutionResult.model_validate(item)
                for item in raw.get("executions", [])
            ]
            self.output_bindings.clear()
            succeeded_execution_ids = {
                item.execution_id
                for item in self.executions
                if item.status == "succeeded"
            }
            for item in raw.get("output_bindings", []):
                try:
                    binding = OutputAssetBinding.model_validate(item)
                except Exception:
                    continue
                # Orphan cleanup (v3 §4.2): drop bindings whose producing
                # execution has no succeeded record in the restored run.
                if binding.execution_id in succeeded_execution_ids:
                    self.output_bindings.register(binding)
            restored_artifacts = {
                item["artifact_id"]: RuntimeArtifact.model_validate(item)
                for item in raw.get("artifacts", [])
            }
            # Update in place (same reason as assets above): the EvidenceRegistry
            # captures this dict at construction; replacing it wholesale would
            # leave the registry with a stale view where post-restore artifact
            # registrations are invisible to evidence reference validation.
            self.artifacts.clear()
            self.artifacts.update(restored_artifacts)
            for item in raw.get("canonical_evidence", []):
                canonical = CanonicalEvidence.model_validate(item)
                self.evidence_registry.restore_record(canonical)
            self.findings = [dict(item) for item in raw.get("findings", [])]
            self.metric_definitions = [
                dict(item) for item in raw.get("metric_definitions", [])
            ]
            self.assumptions = [dict(item) for item in raw.get("assumptions", [])]
            self.verifications = [
                VerificationResult.model_validate(item)
                for item in raw.get("verifications", [])
            ]
            self.evidence = [
                EvidenceItem.model_validate(item)
                for item in raw.get("evidence", [])
            ]
            self._revalidate_restored_canonical_evidence()
            self._revalidate_restored_evidence()
            self.failures = [dict(item) for item in raw.get("failures", [])]
            self.evaluations = [
                TaskEvaluation.model_validate(item)
                for item in raw.get("evaluations", [])
            ]
            self.plan = (
                AnalysisPlan.model_validate(self.run.plan)
                if self.run.plan
                else None
            )
            self.status = self.run.status
            return True
        except (KeyError, OSError, ValueError, json.JSONDecodeError):
            return False

    def _create_retry_run(
        self,
        *,
        question: str,
        external_context: Optional[dict],
        parent_run_id: Optional[str],
        retry_of_step_id: Optional[str],
    ) -> None:
        if not parent_run_id or not retry_of_step_id:
            raise ValueError("Retry runs require parent_run_id and retry_of_step_id")
        if re.fullmatch(r"run_[0-9a-f]{32}", parent_run_id) is None:
            raise ValueError("Invalid parent run id")
        parent_path = self.run_history_dir / f"{parent_run_id}.json"
        try:
            raw = json.loads(parent_path.read_text(encoding="utf-8"))
            parent_task = AnalysisTask.model_validate(raw["task"])
            parent_run = AnalysisRun.model_validate(raw["run"])
        except (KeyError, OSError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError(f"Unable to restore parent run {parent_run_id}") from exc
        if parent_run.run_id != parent_run_id or parent_task.session_id != self.session_id:
            raise ValueError("Parent run does not belong to this session")
        if not any(step.step_id == retry_of_step_id for step in parent_run.steps):
            raise ValueError("Retry step does not belong to the parent run")
        if parent_task.question != question:
            raise ValueError("Retry question does not match the parent task")
        if _semantic_context_identity(parent_task.external_context) != _semantic_context_identity(
            external_context
        ):
            raise ValueError("Retry semantic context does not match the parent task")

        self.task = parent_task.model_copy(deep=True)
        self.task.input_asset_ids = []
        self.assets.clear()
        self.executions = []
        # In place (see state-restore comment): EvidenceRegistry holds this
        # dict reference from construction.
        self.artifacts.clear()
        self.output_bindings.clear()
        self.findings = []
        self.metric_definitions = []
        self.assumptions = []
        self.run = AnalysisRun(
            task_id=self.task.task_id,
            parent_run_id=parent_run_id,
            retry_of_step_id=retry_of_step_id,
            attempt=parent_run.attempt + 1,
        )
        self._persist()

    def _persist(self) -> None:
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        snapshot = self.snapshot()
        fd, temp_path = tempfile.mkstemp(
            dir=str(self.workspace_dir), prefix=".runtime_", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(snapshot, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.state_path)
        except BaseException:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            raise
        try:
            self.run_history_dir.mkdir(parents=True, exist_ok=True)
            archive_path = self.run_history_dir / f"{self.run.run_id}.json"
            archive_fd, archive_temp = tempfile.mkstemp(
                dir=str(self.run_history_dir), prefix=".run_", suffix=".tmp"
            )
            try:
                with os.fdopen(archive_fd, "w", encoding="utf-8") as handle:
                    json.dump(snapshot, handle, ensure_ascii=False, indent=2)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(archive_temp, archive_path)
            except BaseException:
                try:
                    os.unlink(archive_temp)
                except OSError:
                    pass
                raise
        except Exception as exc:
            logger.warning("Runtime history archival failed: %s", exc)
        try:
            from langgraph_langchain.runtime.sqlite_store import SQLiteMetadataStore
            SQLiteMetadataStore(self.workspace_dir.parent / ".analysis_metadata.sqlite").save_snapshot(snapshot)
        except Exception as exc:
            logger.warning("Runtime SQLite persistence failed: %s", exc)


def register_session_artifact(
    session,
    path: Path,
    *,
    created_by_tool: str,
    execution_id: Optional[str] = None,
    step_id: Optional[str] = None,
) -> dict:
    """Register an artifact with the new runtime and legacy session list."""
    runtime = getattr(session, "analysis_runtime", None)
    if isinstance(runtime, AnalysisRuntime):
        try:
            artifact = runtime.register_artifact(
                path,
                created_by_tool=created_by_tool,
                execution_id=execution_id,
                step_id=step_id or getattr(session, "current_runtime_step_id", None),
            )
            metadata = artifact.to_legacy_dict()
        except Exception as exc:
            logger.warning("Runtime artifact registration failed: %s", exc)
            metadata = _legacy_artifact_metadata(session, path)
    else:
        metadata = _legacy_artifact_metadata(session, path)
    session.new_artifacts.append(metadata)
    return metadata


def _legacy_artifact_metadata(session, path: Path) -> dict:
    relative = path.relative_to(session.workspace_dir.parent)
    return {
        "name": path.name,
        "path": str(path),
        "relative_path": str(relative),
        "url": f"/workspace/files/{relative}",
    }


def record_session_execution(session, **kwargs) -> Optional[ExecutionResult]:
    """Record an execution when a session has opted into the new runtime."""
    runtime = getattr(session, "analysis_runtime", None)
    if not isinstance(runtime, AnalysisRuntime):
        return None
    try:
        kwargs.setdefault("step_id", getattr(session, "current_runtime_step_id", None))
        return runtime.record_execution(**kwargs)
    except Exception as exc:
        logger.warning("Runtime execution recording failed: %s", exc)
        return None


def register_session_dataframe(session, **kwargs) -> Optional[DataAsset]:
    """Register a dataframe without making metadata failure fatal to analysis."""
    runtime = getattr(session, "analysis_runtime", None)
    if not isinstance(runtime, AnalysisRuntime):
        return None
    try:
        return runtime.register_dataframe(**kwargs)
    except Exception as exc:
        logger.warning("Runtime data asset registration failed: %s", exc)
        return None


class SessionExecutionRecorder:
    """Idempotent compatibility recorder for one synchronous tool call."""

    def __init__(
        self,
        session,
        *,
        tool_name: str,
        code_or_query: Optional[str] = None,
        execution_id: Optional[str] = None,
    ) -> None:
        self.session = session
        self.tool_name = tool_name
        self.code_or_query = code_or_query
        # Canonical execution id injection (v3 §5.2); legacy callers without a
        # Runtime context keep generating their own id as a fallback.
        self.execution_id = execution_id or new_id("exec")
        self.execution_id_is_canonical = bool(execution_id)
        self.step_id = getattr(session, "current_runtime_step_id", None)
        self.started_at = time.monotonic()
        self.artifact_ids: list[str] = []
        self.completed = False

    def register_artifact(self, path: Path) -> dict:
        metadata = register_session_artifact(
            self.session,
            path,
            created_by_tool=self.tool_name,
            execution_id=self.execution_id,
            step_id=self.step_id,
        )
        artifact_id = metadata.get("artifact_id")
        if artifact_id:
            self.artifact_ids.append(artifact_id)
        return metadata

    def succeed(self, stdout_preview: str = "") -> Optional[ExecutionResult]:
        return self._complete(status="succeeded", stdout_preview=stdout_preview)

    def fail(
        self,
        message: str,
        *,
        error_type: str = "ToolExecutionError",
        stdout_preview: str = "",
    ) -> Optional[ExecutionResult]:
        return self._complete(
            status="failed",
            stdout_preview=stdout_preview,
            error={"type": error_type, "message": message[:1000]},
        )

    def revision(
        self,
        message: str,
        *,
        feedback_type: str = "ValidationFeedback",
        stdout_preview: str = "",
    ) -> Optional[ExecutionResult]:
        """Record recoverable validation feedback without counting it as failure."""
        return self._complete(
            status="needs_revision",
            stdout_preview=stdout_preview,
            error={"type": feedback_type, "message": message[:1000]},
        )

    def _complete(
        self,
        *,
        status: str,
        stdout_preview: str,
        error: Optional[dict] = None,
    ) -> Optional[ExecutionResult]:
        if self.completed:
            return None
        self.completed = True
        return record_session_execution(
            self.session,
            execution_id=self.execution_id,
            step_id=self.step_id,
            tool_name=self.tool_name,
            status=status,
            code_or_query=self.code_or_query,
            output_artifact_ids=self.artifact_ids,
            stdout_preview=stdout_preview,
            error=error,
            duration_ms=(time.monotonic() - self.started_at) * 1000,
        )
