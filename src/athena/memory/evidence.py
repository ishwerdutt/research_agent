from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3

from pydantic import BaseModel, Field

from athena.core.harness.errors import ToolError
from athena.sandbox.result import ArtifactRecord, ExecutionResult
from athena.sandbox.workspace import resolve_workspace_path
from athena.verification.report import VerificationReport

_EXECUTION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def _validate_execution_id(execution_id: str) -> str:
    if not _EXECUTION_ID_RE.match(execution_id):
        raise ToolError(f"Invalid execution_id {execution_id!r}.")
    return execution_id


class EvidenceRecord(BaseModel):
    """Immutable verification evidence bundle persisted under outputs/execution_<id>/."""

    execution_id: str
    project_id: str = ""
    command: list[str] = Field(default_factory=list)
    exit_code: int | None = None
    timed_out: bool = False
    duration_seconds: float = 0.0
    evidence_dir: str
    execution_json_path: str
    stdout_log_path: str
    stderr_log_path: str
    artifacts: list[ArtifactRecord] = Field(default_factory=list)
    verification: VerificationReport | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class EvidenceStore:
    """Persists immutable execution_<id> evidence bundles and indexes them in SQLite."""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = Path(db_path).resolve()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS executions (
                        execution_id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        exit_code INTEGER,
                        timed_out INTEGER NOT NULL,
                        duration_seconds REAL NOT NULL,
                        passed INTEGER NOT NULL,
                        total_tests INTEGER NOT NULL,
                        passed_tests INTEGER NOT NULL,
                        failed_tests INTEGER NOT NULL,
                        evidence_dir TEXT NOT NULL,
                        execution_json_path TEXT NOT NULL,
                        summary TEXT NOT NULL
                    )
                    """
                )

    def save(
        self,
        project_root: Path,
        execution: ExecutionResult,
        *,
        project_id: str = "",
        report: VerificationReport | None = None,
    ) -> EvidenceRecord:
        """Persist an immutable execution_<id> evidence directory and index it in SQLite."""
        exec_id = _validate_execution_id(execution.execution_id)
        resolved_root = project_root.resolve()
        outputs_dir = resolve_workspace_path(resolved_root, "outputs")
        outputs_dir.mkdir(parents=True, exist_ok=True)

        bundle_rel = f"outputs/execution_{exec_id}"
        bundle_dir = resolve_workspace_path(resolved_root, bundle_rel)
        if bundle_dir.exists():
            raise ToolError(
                f"Evidence bundle '{bundle_rel}' already exists and is immutable."
            )

        with closing(self._connect()) as conn:
            existing = conn.execute(
                "SELECT 1 FROM executions WHERE execution_id = ?",
                (exec_id,),
            ).fetchone()
            if existing is not None:
                raise ToolError(
                    f"Execution '{exec_id}' is already recorded in EvidenceStore."
                )

        bundle_dir.mkdir(parents=True, exist_ok=False)
        try:
            stdout_path = bundle_dir / "stdout.log"
            stderr_path = bundle_dir / "stderr.log"
            stdout_path.write_text(execution.stdout, encoding="utf-8")
            stderr_path.write_text(execution.stderr, encoding="utf-8")

            archived_artifacts: list[ArtifactRecord] = []
            artifacts_dir = bundle_dir / "artifacts"
            if execution.artifacts:
                artifacts_dir.mkdir(parents=True, exist_ok=True)
                for artifact in execution.artifacts:
                    raw_src = resolved_root / artifact.path
                    if raw_src.is_symlink():
                        continue
                    src = resolve_workspace_path(resolved_root, artifact.path)
                    if not src.is_file():
                        continue
                    dest = resolve_workspace_path(
                        artifacts_dir, Path(artifact.path).name
                    )
                    if dest.exists():
                        safe_rel = artifact.path.replace("/", "_")
                        dest = resolve_workspace_path(artifacts_dir, safe_rel)
                    shutil.copy2(src, dest)
                    archived_artifacts.append(
                        artifact.model_copy(
                            update={"path": dest.relative_to(resolved_root).as_posix()}
                        )
                    )

            record = EvidenceRecord(
                execution_id=exec_id,
                project_id=project_id,
                command=list(execution.command),
                exit_code=execution.exit_code,
                timed_out=execution.timed_out,
                duration_seconds=execution.duration_seconds,
                evidence_dir=bundle_rel,
                execution_json_path=f"{bundle_rel}/execution.json",
                stdout_log_path=f"{bundle_rel}/stdout.log",
                stderr_log_path=f"{bundle_rel}/stderr.log",
                artifacts=archived_artifacts,
                verification=report,
            )

            exec_json_path = bundle_dir / "execution.json"
            exec_json_path.write_text(
                json.dumps(record.model_dump(mode="json"), indent=2),
                encoding="utf-8",
            )

            passed_flag = (
                1
                if (
                    report.success
                    if report is not None
                    else (execution.exit_code == 0 and not execution.timed_out)
                )
                else 0
            )
            total_tests = report.total if report is not None else 0
            passed_tests = report.passed if report is not None else 0
            failed_tests = report.failed if report is not None else 0
            summary = (
                report.summary
                if report is not None
                else f"exit_code={execution.exit_code}, timed_out={execution.timed_out}"
            )

            with closing(self._connect()) as conn:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO executions (
                            execution_id, project_id, created_at, exit_code, timed_out,
                            duration_seconds, passed, total_tests, passed_tests, failed_tests,
                            evidence_dir, execution_json_path, summary
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            exec_id,
                            project_id,
                            record.created_at.isoformat(),
                            execution.exit_code,
                            1 if execution.timed_out else 0,
                            execution.duration_seconds,
                            passed_flag,
                            total_tests,
                            passed_tests,
                            failed_tests,
                            bundle_rel,
                            os.path.relpath(exec_json_path, self._db_path.parent),
                            summary,
                        ),
                    )
        except Exception:
            shutil.rmtree(bundle_dir, ignore_errors=True)
            raise

        return record

    def _resolve_json_path(self, stored_path: str) -> Path:
        p = Path(stored_path)
        if p.is_absolute():
            return p
        return (self._db_path.parent / p).resolve()

    def get(self, execution_id: str) -> EvidenceRecord:
        """Load an EvidenceRecord by execution_id from the SQLite index and execution.json."""
        exec_id = _validate_execution_id(execution_id)
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT execution_json_path FROM executions WHERE execution_id = ?",
                (exec_id,),
            ).fetchone()
        if row is None:
            raise ToolError(f"Execution '{exec_id}' not found in EvidenceStore.")

        json_path = self._resolve_json_path(row["execution_json_path"])
        if not json_path.is_file():
            raise ToolError(f"Evidence file missing at '{json_path}'.")
        return EvidenceRecord.model_validate_json(json_path.read_text(encoding="utf-8"))

    def list_executions(
        self,
        *,
        project_id: str | None = None,
        limit: int = 50,
    ) -> list[EvidenceRecord]:
        """List recorded EvidenceRecords ordered newest first."""
        query = "SELECT execution_json_path FROM executions"
        params: list[object] = []
        if project_id is not None:
            query += " WHERE project_id = ?"
            params.append(project_id)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)

        with closing(self._connect()) as conn:
            rows = conn.execute(query, params).fetchall()

        records: list[EvidenceRecord] = []
        for row in rows:
            json_path = self._resolve_json_path(row["execution_json_path"])
            if json_path.is_file():
                records.append(
                    EvidenceRecord.model_validate_json(json_path.read_text(encoding="utf-8"))
                )
        return records
