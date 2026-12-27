"""The copies a server keeps of its finished jobs, when it is set to."""

import gzip
import json
import logging

import pytest

from retimer.api.config import ApiSettings, ConfigError
from retimer.api.kept import JOB, KeptJobs
from retimer.api.store import (
    IMAGE_SUBTITLE,
    MATCHED_REFERENCE,
    MAX_ATTEMPTS,
    PLAN,
    REFERENCE_AUDIO,
    REPORT,
    RESULT,
    TARGET,
    JobStore,
    reference_file,
)
from retimer.providers import ProviderError

from .api_helpers import AUDIO, make_service, shifted
from .test_api_security import base_env
from .test_api_store import DAY, Clock, queue


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(tmp_path, clock):
    kept = KeptJobs(tmp_path / "kept", keep_s=30 * DAY, max_bytes=10_000, clock=clock)
    return JobStore(tmp_path / "data", retention_s=DAY, clock=clock, kept=kept)


def copies(store: JobStore) -> list:
    return sorted(store.kept.directory.iterdir())


def record(copy) -> dict:
    return json.loads((copy / JOB).read_text(encoding="utf-8"))


def end(store: JobStore, **files: str) -> str:
    """A job that ran to its end, with these files in its directory."""
    job_id = queue(store)
    for name, content in files.items():
        (store.directory(job_id) / name).write_text(content)
    store.claim()
    store.finish(job_id, "synced")
    return job_id


def test_a_server_keeps_nothing_unless_it_is_set_to(tmp_path):
    service = make_service(tmp_path)
    target, reference = shifted()
    service.finished({"target": target, "reference_subtitle": reference})
    service.worker.housekeeping()

    assert service.settings.keep_subtitles_days == 0
    assert service.store.kept is None
    assert not service.settings.kept_dir.exists()


def test_what_went_in_and_came_out_outlives_the_job(tmp_path):
    service = make_service(tmp_path, keep_subtitles_days=30)
    target, reference = shifted()
    job_id = service.client.post(
        "/v1/jobs",
        files=[
            ("target", ("逃げ上手の若君 S02E01.srt", target)),
            ("reference_subtitle", ("track.srt", reference)),
        ],
        data={"options": '{"matched_reference": true}'},
    ).json()["id"]
    service.run()
    job = service.client.get(f"/v1/jobs/{job_id}").json()
    result = service.client.get(job["links"]["result"]).content
    matched = service.client.get(job["links"]["matched_reference"]).content
    # The Jellyfin plugin does this as soon as it has the result.
    assert service.client.delete(job["links"]["self"]).status_code == 204
    service.worker.housekeeping()

    (copy,) = copies(service.store)
    assert copy.name.endswith(job_id)
    assert {path.name for path in copy.iterdir()} == {
        TARGET,
        reference_file(0),
        RESULT,
        MATCHED_REFERENCE,
        PLAN,
        REPORT,
        JOB,
    }
    assert (copy / TARGET).read_bytes() == target
    assert (copy / reference_file(0)).read_bytes() == reference
    assert (copy / RESULT).read_bytes() == result
    assert (copy / MATCHED_REFERENCE).read_bytes() == matched
    # The name is written as it is, so that a search for it finds the job.
    assert "逃げ上手の若君 S02E01.srt" in (copy / JOB).read_text(encoding="utf-8")
    kept = record(copy)
    assert (kept["id"], kept["owner"], kept["outcome"]) == (job_id, "al", "synced")
    assert kept["request"] == job["request"]
    assert kept["summary"] == job["summary"]
    assert kept["finished_at"] and kept["code"].endswith("retimer")


def test_a_failed_job_keeps_its_input_and_its_error(tmp_path, monkeypatch):
    service = make_service(tmp_path, keep_subtitles_days=30)

    def broken(*args, **kwargs):
        raise ProviderError("down")

    monkeypatch.setattr("retimer.pipeline.prepare", broken)
    target, reference = shifted()
    job = service.finished({"target": target, "reference_subtitle": reference})
    assert job["outcome"] == "failed"

    (copy,) = copies(service.store)
    assert {path.name for path in copy.iterdir()} == {TARGET, reference_file(0), JOB}
    assert record(copy)["error"]["code"] == "provider_error"


def test_a_job_that_brought_the_worker_down_is_kept_too(store):
    job_id = queue(store)
    for _ in range(MAX_ATTEMPTS):
        store.claim()
        store.recover()

    (copy,) = copies(store)
    assert copy.name.endswith(job_id)
    assert record(copy)["error"]["code"] == "interrupted"


def test_audio_is_not_kept_and_pictures_are_packed(store):
    job_id = queue(store, files=(TARGET, REFERENCE_AUDIO, IMAGE_SUBTITLE))
    store.claim()
    store.finish(job_id, "transcribed")

    (copy,) = copies(store)
    assert {path.name for path in copy.iterdir()} == {TARGET, f"{IMAGE_SUBTITLE}.gz", JOB}
    assert gzip.decompress((copy / f"{IMAGE_SUBTITLE}.gz").read_bytes()) == b"content"


def test_no_call_of_the_api_carries_audio_into_the_copies(tmp_path):
    service = make_service(tmp_path, keep_subtitles_days=30)
    target, reference = shifted()
    service.finished({"target": target, "reference_subtitle": reference, "reference_audio": AUDIO})

    (copy,) = copies(service.store)
    assert all(AUDIO not in path.read_bytes() for path in copy.iterdir())


def test_a_job_is_kept_once_however_often_it_is_closed(store):
    job_id = end(store, result="first")
    (store.directory(job_id) / RESULT).write_text("later")
    store.finish(job_id, "synced")

    (copy,) = copies(store)
    assert (copy / RESULT).read_text() == "first"


def test_a_copy_from_before_a_stop_is_replaced(store):
    job_id = queue(store)
    job = store.claim()
    # The service stopped after the copy was made and before the job was closed.
    store.kept.keep(job, store.directory(job_id), leave_out=(), pack=IMAGE_SUBTITLE)
    (store.directory(job_id) / RESULT).write_text("second run")
    store.finish(job_id, "synced")

    (copy,) = copies(store)
    assert (copy / RESULT).read_text() == "second run"
    assert record(copy)["outcome"] == "synced"


def test_copies_are_deleted_when_their_time_is_up(store, clock):
    end(store)
    clock.now += 20 * DAY
    end(store)
    assert store.kept.sweep() == 0

    clock.now += 11 * DAY
    assert store.kept.sweep() == 1
    assert len(copies(store)) == 1


def test_the_oldest_copies_go_when_they_measure_too_much(store, clock):
    ids = []
    for _ in range(4):
        ids.append(end(store, result="x" * 3_000))
        clock.now += 60

    deleted = store.kept.sweep()

    left = [copy.name[-32:] for copy in copies(store)]
    assert deleted == len(ids) - len(left) > 0
    assert left and left == ids[-len(left) :]


def test_only_copies_are_swept(store, clock):
    notes = store.kept.directory / "notes"
    notes.mkdir()
    fresh = store.kept.directory / ".partial-0"
    fresh.mkdir()
    clock.now += 365 * DAY

    assert store.kept.sweep() == 0
    assert notes.is_dir() and fresh.is_dir()


def test_a_copy_that_cannot_be_made_does_not_harm_the_job(tmp_path, monkeypatch, caplog):
    service = make_service(tmp_path, keep_subtitles_days=30)

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("retimer.api.kept.shutil.copyfile", full)
    target, reference = shifted()
    with caplog.at_level(logging.ERROR, logger="retimer.api"):
        job = service.finished({"target": target, "reference_subtitle": reference})

    assert job["outcome"] == "synced"
    assert service.client.get(job["links"]["result"]).status_code == 200
    assert copies(service.store) == []
    assert "could not be kept" in caplog.text


def test_keeping_is_set_in_the_environment(tmp_path):
    from retimer.api.auth import new_key

    env = {**base_env(new_key("al")[1]), "RETIMER_DATA_DIR": str(tmp_path)}
    settings = ApiSettings.from_env(
        {**env, "RETIMER_KEEP_SUBTITLES_DAYS": "90", "RETIMER_KEEP_SUBTITLES_MB": "10"}
    )
    assert settings.keep_subtitles_days == 90
    assert settings.keep_subtitles_bytes == 10 * 1024 * 1024
    assert settings.kept_dir == tmp_path / "kept"

    for name, value in (("DAYS", "-1"), ("DAYS", "long"), ("MB", "0")):
        with pytest.raises(ConfigError):
            ApiSettings.from_env({**env, f"RETIMER_KEEP_SUBTITLES_{name}": value})
