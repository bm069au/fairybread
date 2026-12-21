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
        assert work.park_job(original, "Rejected.")
        failed_retry = work.begin_job(
            "Repair", target="fairybread", retry_of=original
        )
        assert work.park_job(failed_retry, "Retry failed.")
        assert work.full_record(original) is not None
        retry = work.begin_job(
            "Repair", target="fairybread", retry_of=original
        )
        assert work.complete_job(retry, verified=True)
        assert work.full_record(original) is None
        assert work.full_record(failed_retry) is not None