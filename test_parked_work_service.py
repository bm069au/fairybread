from pathlib import Path
from unittest.mock import patch

import parked_work_service as work


def _temporary_root(tmp_path):
    root = Path(tmp_path) / "parked_work"
    root.mkdir(exist_ok=True)
    return patch.object(work, "_root", return_value=root)


def test_parked_work_preservation(tmp_path):
    with _temporary_root(tmp_path):
        assert work.awareness_flag() == ""
        original = "  Fix external app\nKeep indentation.\n"
        code = "def example():\n    return 'preserved'\n"
        jid = work.begin_job(original, target="external")
        work.record_event(jid, "provider", "Responded", provider="gemini")
        work.preserve_code(jid, code, provider="gemini", patch=True)
        assert work.park_job(jid, "Validation failed.", "Full failure detail.")
        assert work.counts() == (1, 0)
        assert not work.complete_job(jid, verified=True)
        record = work.full_record(jid)
        assert record["original_input"] == original
        assert record["providers"] == ["gemini"]
        assert any(e["body"] == code for e in record["events"])
        assert code not in work.awareness_flag()
        assert original not in work.awareness_flag()
        assert "original_input" not in work.list_parked()[0]
        assert not work.clear_parked(jid)
        assert work.clear_parked(jid, confirmed=True)
        assert work.awareness_flag() == ""


def test_short_id_recovers_original_without_mutation(tmp_path):
    import uuid

    with _temporary_root(tmp_path):
        expected_id = "ee2bf6b7" + "1" * 24
        original = "  Repair Fairybread\nPreserve original work.\n"
        artifact = "BEGIN ORIGINAL\n" + ("x" * 50000) + "\nEND ORIGINAL"
        with patch.object(
            work.uuid, "uuid4", return_value=uuid.UUID(hex=expected_id)
        ):
            jid = work.begin_job(original, target="fairybread")
        assert jid == expected_id
        assert work.preserve_code(
            jid, artifact, provider="openai", patch=True
        )
        assert work.park_job(jid, "Original failure.", "Full diagnostic.")
        before = work.full_record(jid)

        recovered = work.full_record("ee2bf6b7")
        assert recovered == before
        assert recovered["id"] == expected_id
        assert recovered["original_input"] == original
        assert recovered["failure"] == "Full diagnostic."
        assert any(
            event["kind"] == "patch" and event["body"] == artifact
            for event in recovered["events"]
        )
        assert work.full_record("EE2BF6B7") == before
        assert work.full_record("ee2bf6b71111") == before
        assert work.full_record("ffffffff") is None
        assert work.full_record(jid) == before
        assert work.counts() == (1, 1)

def test_short_id_rejects_ambiguous_parked_records(tmp_path):
    import uuid
    import pytest

    with _temporary_root(tmp_path):
        ids = ["ee2bf6b7" + suffix * 24 for suffix in ("1", "2")]
        originals = {}
        for jid in ids:
            with patch.object(
                work.uuid, "uuid4", return_value=uuid.UUID(hex=jid)
            ):
                created = work.begin_job(
                    "Original " + jid, target="fairybread"
                )
            assert created == jid
            assert work.preserve_code(jid, "Artifact " + jid, patch=True)
            assert work.park_job(jid, "Preserve this record.")
            originals[jid] = work.full_record(jid)

        with pytest.raises(ValueError, match="Ambiguous parked job ID"):
            work.full_record("ee2bf6b7")

        for jid in ids:
            assert work.full_record(jid[:9]) == originals[jid]
            assert work.full_record(jid) == originals[jid]
        assert work.counts() == (2, 2)

def test_short_id_cannot_mutate_original(tmp_path):
    import pytest

    with _temporary_root(tmp_path):
        jid = work.begin_job("Protected original", target="fairybread")
        assert work.preserve_code(jid, "Protected artifact", patch=True)
        assert work.park_job(jid, "Do not delete.")
        original = work.full_record(jid)
        short_id = jid[:8]

        assert work.full_record(short_id) == original
        with pytest.raises(ValueError):
            work.complete_job(short_id, verified=True)
        with pytest.raises(ValueError):
            work.begin_job(
                "Unsafe retry", target="fairybread", retry_of=short_id
            )
        with pytest.raises(ValueError):
            work.park_job(short_id, "Unsafe mutation.")
        with pytest.raises(ValueError):
            work.discard_in_flight(short_id)

        assert work.full_record(jid) == original
        assert work.counts() == (1, 1)

def test_parked_work_success_and_reboot(tmp_path):
    with _temporary_root(tmp_path):
        jid = work.begin_job("Apply patch", target="fairybread")
        assert not work.complete_job(jid)
        assert work.awaiting_verification(jid)
        assert work.recover_interrupted_jobs() == []
        assert jid in work.pending_verification_ids()
        assert work.complete_job(jid, verified=True)
        assert jid not in work.pending_verification_ids()
        assert work.counts() == (0, 0)


def test_parked_work_crash_and_parallel_isolation(tmp_path):
    with _temporary_root(tmp_path):
        active = work.begin_job("Still running", target="external")
        abandoned = work.begin_job("Interrupted", target="external")
        try:
            assert work.recover_interrupted_jobs() == []
            work._release(abandoned)
            assert work.recover_interrupted_jobs() == [abandoned]
            assert work.counts() == (1, 1)
            assert work.full_record(abandoned)["target"] == "external"
            assert work.recover_interrupted_jobs() == []
            assert work.complete_job(active, verified=True)
        finally:
            work._release(active)
            work._release(abandoned)


def test_parked_work_retry_preserves_original(tmp_path):
    with _temporary_root(tmp_path):
        original = work.begin_job("Repair", target="fairybread")
        original_code = "first artifact\n" + ("x" * 30000) + "\nEND ORIGINAL"
        assert work.preserve_code(
            original, original_code, provider="gemini", patch=True
        )
        assert work.park_job(original, "Rejected.", "Original failure.")
        original_record = work.full_record(original)

        failed_retry = work.begin_job(
            "Repair", target="fairybread", retry_of=original
        )
        retry_code = "retry artifact\n" + ("y" * 30000) + "\nEND RETRY"
        assert work.preserve_code(
            failed_retry, retry_code, provider="openai", patch=True
        )
        assert work.park_job(failed_retry, "Retry failed.", "Retry failure.")

        assert work.counts() == (2, 2)
        assert work.full_record(original) == original_record
        assert original_record["failure"] == "Original failure."
        assert any(
            event["kind"] == "patch" and event["body"] == original_code
            for event in original_record["events"]
        )

        failed_record = work.full_record(failed_retry)
        assert failed_record["retry_of"] == original
        assert failed_record["failure"] == "Retry failure."
        assert any(
            event["kind"] == "patch" and event["body"] == retry_code
            for event in failed_record["events"]
        )

        retry = work.begin_job(
            "Repair", target="fairybread", retry_of=original
        )
        assert not work.complete_job(retry)
        assert work.full_record(original) == original_record
        assert work.complete_job(retry, verified=True)
        assert work.full_record(original) is None
        assert work.full_record(failed_retry) == failed_record
        assert work.counts() == (1, 1)

def test_interrupted_retry_preserves_original(tmp_path):
    with _temporary_root(tmp_path):
        original = work.begin_job("Recover me", target="external")
        assert work.preserve_code(original, "Original artifact", patch=True)
        assert work.park_job(original, "Original failed.")
        original_record = work.full_record(original)

        retry = work.begin_job(
            "Recover me", target="external", retry_of=original
        )
        try:
            assert work.preserve_code(retry, "Interrupted artifact", patch=True)
            work._release(retry)
            assert work.recover_interrupted_jobs() == [retry]
            assert work.full_record(original) == original_record
            recovered = work.full_record(retry)
            assert recovered["retry_of"] == original
            assert recovered["critical"] == 1
            assert any(
                event["body"] == "Interrupted artifact"
                for event in recovered["events"]
            )
            assert work.counts() == (2, 1)
            assert work.recover_interrupted_jobs() == []
        finally:
            work._release(retry)

def test_discarded_retry_preserves_original(tmp_path):
    with _temporary_root(tmp_path):
        original = work.begin_job("Repair", target="fairybread")
        assert work.park_job(original, "Original failed.")
        original_record = work.full_record(original)

        retry = work.begin_job(
            "Repair", target="fairybread", retry_of=original
        )
        try:
            assert work.discard_in_flight(retry)
            assert work.full_record(original) == original_record
            assert work.counts() == (1, 1)
        finally:
            work._release(retry)

def test_recovery_does_not_park_newly_verifying_job(tmp_path):
    with _temporary_root(tmp_path):
        jid = work.begin_job("Stage patch", target="fairybread")
        try:
            assert work.preserve_code(
                jid, "Staged artifact", provider="openai", patch=True
            )
            work._release(jid)
            acquire = work._acquire

            def transition_before_acquire(candidate):
                # Simulate another process staging the job after the
                # recovery scan but before recovery acquires its lease.
                assert candidate == jid
                assert work.awaiting_verification(candidate)
                return acquire(candidate)

            with patch.object(
                work, "_acquire", side_effect=transition_before_acquire
            ) as mocked_acquire:
                assert work.recover_interrupted_jobs() == []
                mocked_acquire.assert_called_once_with(jid)

            assert jid in work.pending_verification_ids()
            assert jid not in work._LEASES
            assert work.counts() == (0, 0)
            assert work.recover_interrupted_jobs() == []
            assert work.complete_job(jid, verified=True)
            assert jid not in work.pending_verification_ids()
        finally:
            work._release(jid)

def test_verification_failure_preserves_retry_and_original(tmp_path):
    with _temporary_root(tmp_path):
        original = work.begin_job("Repair", target="fairybread")
        assert work.preserve_code(
            original, "Original artifact", provider="gemini", patch=True
        )
        assert work.park_job(original, "Original failed.")
        original_record = work.full_record(original)

        retry = work.begin_job(
            "Repair", target="fairybread", retry_of=original
        )
        try:
            artifact = "BEGIN RETRY\n" + ("z" * 50000) + "\nEND RETRY"
            assert work.preserve_code(
                retry, artifact, provider="openai", patch=True
            )
            assert work.awaiting_verification(retry)
            assert retry in work.pending_verification_ids()
            assert work.recover_interrupted_jobs() == []
            assert work.full_record(original) == original_record

            assert work.park_job(
                retry,
                "Live verification failed.",
                "Application rolled back.",
                internal=True,
            )
            assert retry not in work.pending_verification_ids()
            assert work.full_record(original) == original_record

            record = work.full_record(retry)
            assert record["retry_of"] == original
            assert record["failure"] == "Application rolled back."
            assert record["critical"] == 1
            assert any(
                event["kind"] == "patch"
                and event["body"] == artifact
                and event["provider"] == "openai"
                for event in record["events"]
            )
            assert not work.complete_job(retry, verified=True)
            assert work.full_record(retry) == record
            assert work.full_record(original) == original_record
            assert work.counts() == (2, 2)
        finally:
            work._release(retry)