import hashlib
from pathlib import Path

from athena.sandbox.result import ArtifactRecord

_PLOT_EXTS = frozenset({".png", ".svg", ".jpg", ".jpeg", ".pdf"})
_LOG_EXTS = frozenset({".log", ".txt", ".xml"})
_DATA_EXTS = frozenset({".json", ".csv", ".npy", ".npz", ".parquet"})
_IGNORED_EXTS = frozenset({".sqlite", ".sqlite3", ".sqlite-wal", ".sqlite-shm", ".sqlite-journal", ".db", ".db-wal", ".db-shm", ".db-journal"})
_WATCH_DIRS: tuple[str, ...] = ("outputs", "artifacts", "experiments")


def _should_ignore_path(rel_path: Path) -> bool:
    """Exclude immutable outputs/execution_* bundles and live SQLite database/WAL files."""
    parts = rel_path.parts
    if len(parts) >= 2 and parts[0] == "outputs" and parts[1].startswith("execution_"):
        return True
    name = rel_path.name.lower()
    if any(name.endswith(ext) for ext in _IGNORED_EXTS):
        return True
    return False


def _classify_artifact(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in _PLOT_EXTS:
        return "plot"
    if suffix in _LOG_EXTS:
        return "log"
    if suffix in _DATA_EXTS:
        return "data"
    return "file"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


class ArtifactCollector:
    """Snapshots output directories and collects artifacts created or updated during a run."""

    def __init__(self, watch_dirs: tuple[str, ...] = _WATCH_DIRS) -> None:
        self._watch_dirs = watch_dirs

    def snapshot(self, project_root: Path) -> dict[str, tuple[int, int]]:
        """Capture relative path -> (mtime_ns, size_bytes) before execution."""
        resolved_root = project_root.resolve()
        state: dict[str, tuple[int, int]] = {}
        for rel_dir in self._watch_dirs:
            target_dir = resolved_root / rel_dir
            if not target_dir.is_dir():
                continue
            for entry in target_dir.rglob("*"):
                if entry.is_symlink() or not entry.is_file():
                    continue
                resolved_entry = entry.resolve()
                if not resolved_entry.is_relative_to(resolved_root):
                    continue
                rel_path = entry.relative_to(resolved_root)
                if _should_ignore_path(rel_path):
                    continue
                stat = resolved_entry.stat()
                state[rel_path.as_posix()] = (stat.st_mtime_ns, stat.st_size)
        return state

    def collect(
        self,
        project_root: Path,
        before: dict[str, tuple[int, int]],
    ) -> list[ArtifactRecord]:
        """Return ArtifactRecord entries for files created or modified since snapshot."""
        resolved_root = project_root.resolve()
        collected: list[ArtifactRecord] = []
        for rel_dir in self._watch_dirs:
            target_dir = resolved_root / rel_dir
            if not target_dir.is_dir():
                continue
            for entry in sorted(target_dir.rglob("*"), key=lambda p: p.as_posix()):
                if entry.is_symlink() or not entry.is_file():
                    continue
                resolved_entry = entry.resolve()
                if not resolved_entry.is_relative_to(resolved_root):
                    continue
                rel_path = entry.relative_to(resolved_root)
                if _should_ignore_path(rel_path):
                    continue
                stat = resolved_entry.stat()
                rel = rel_path.as_posix()
                sig = (stat.st_mtime_ns, stat.st_size)
                if before.get(rel) == sig:
                    continue
                collected.append(
                    ArtifactRecord(
                        path=rel,
                        size_bytes=stat.st_size,
                        sha256=_sha256_file(resolved_entry),
                        artifact_type=_classify_artifact(entry),
                    )
                )
        return collected
