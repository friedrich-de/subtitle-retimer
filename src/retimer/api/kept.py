"""Copies of finished jobs, so that a bad result can be looked into later.

Off unless the server is set to it. Every job that ends leaves a directory
under `kept`: the subtitles that were sent, the subtitles that came out, the
plan, the report, and `job.json` with everything the job's row says. Audio is
never kept. The copies are for whoever runs the server, and no call of the API
reaches them. They outlive the job: clients delete a job as soon as they have
its result.

A copy has the file names of the job's own directory, so nothing a client sends
names a file here either. The names the files came with are in `job.json`.
"""

from __future__ import annotations

import gzip
import json
import logging
import re
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import retimer

if TYPE_CHECKING:
    from retimer.api.store import Job

log = logging.getLogger("retimer.api")

JOB = "job.json"
_TIME = "%Y%m%dT%H%M%SZ"
# When the job came in, then its id, so that the names sort by age.
_NAME = re.compile(r"(\d{8}T\d{6}Z)-[0-9a-f]{32}")
# A copy that is being made. One that is older than this was cut off.
_PARTIAL = ".partial-"
_PARTIAL_AGE_S = 3600.0


def _iso(value: float | None) -> str | None:
    return None if value is None else datetime.fromtimestamp(value, UTC).isoformat()


def _record(job: Job) -> dict[str, Any]:
    return {
        "id": job.id,
        "owner": job.owner,
        "outcome": job.outcome,
        "created_at": _iso(job.created_at),
        "started_at": _iso(job.started_at),
        "finished_at": _iso(job.finished_at),
        "attempts": job.attempts,
        "cost_usd": job.cost_usd,
        # Where the code ran from. On a server that is the directory of the
        # release, which has the commit in its name.
        "code": str(Path(retimer.__file__).resolve().parent),
        "request": job.request,
        "summary": job.summary,
        "error": job.error,
    }


class KeptJobs:
    """The directory of the copies: puts one in, and takes out what is too old or too much."""

    def __init__(self, directory: Path, *, keep_s: float, max_bytes: int, clock=time.time) -> None:
        self.directory = Path(directory)
        self.keep_s = keep_s
        self.max_bytes = max_bytes
        self._clock = clock
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)

    def path(self, job: Job) -> Path:
        created = datetime.fromtimestamp(job.created_at, UTC).strftime(_TIME)
        return self.directory / f"{created}-{job.id}"

    def keep(self, job: Job, files: Path, *, leave_out: tuple[str, ...], pack: str) -> bool:
        """Copy the files of a job that has ended. Returns whether that worked.

        `leave_out` are the files that are not kept, and `pack` is the one that
        is worth compressing. A copy that cannot be made is logged and nothing
        more: the job is what the client is waiting for.
        """
        partial = self.directory / f"{_PARTIAL}{job.id}"
        final = self.path(job)
        try:
            shutil.rmtree(partial, ignore_errors=True)
            partial.mkdir(mode=0o700)
            for source in sorted(files.iterdir()):
                if source.name in leave_out or not source.is_file():
                    continue
                if source.name == pack:
                    with (
                        source.open("rb") as plain,
                        gzip.open(partial / f"{pack}.gz", "wb", compresslevel=6) as packed,
                    ):
                        shutil.copyfileobj(plain, packed, 1024 * 1024)
                else:
                    shutil.copyfile(source, partial / source.name)
            text = json.dumps(_record(job), indent=2, ensure_ascii=False)
            (partial / JOB).write_text(text + "\n", encoding="utf-8")
            # A job that was started over after a stop may have a copy already.
            shutil.rmtree(final, ignore_errors=True)
            partial.rename(final)
        except Exception:
            log.exception("job %s: its files could not be kept", job.id)
            shutil.rmtree(partial, ignore_errors=True)
            return False
        return True

    def sweep(self) -> int:
        """Delete the copies past their time, then the oldest until the rest fits.

        Returns how many were deleted. What does not look like a copy is left alone.
        """
        copies: list[tuple[float, str, Path]] = []
        for path in self.directory.iterdir():
            if path.name.startswith(_PARTIAL):
                self._drop_cut_off(path)
                continue
            match = _NAME.fullmatch(path.name)
            if match:
                created = datetime.strptime(match[1], _TIME).replace(tzinfo=UTC).timestamp()
                copies.append((created, path.name, path))
        copies.sort(reverse=True)
        oldest = self._clock() - self.keep_s
        total = 0
        deleted = 0
        full = False
        for created, _, path in copies:
            total += _size(path)
            full = full or total > self.max_bytes
            if full or created < oldest:
                shutil.rmtree(path, ignore_errors=True)
                deleted += 1
        return deleted

    @staticmethod
    def _drop_cut_off(path: Path) -> None:
        try:
            age = time.time() - path.stat().st_mtime
        except OSError:
            return
        if age > _PARTIAL_AGE_S:
            shutil.rmtree(path, ignore_errors=True)


def _size(directory: Path) -> int:
    return sum(path.stat().st_size for path in directory.iterdir() if path.is_file())
