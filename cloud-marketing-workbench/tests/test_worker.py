from __future__ import annotations

from backend.worker import JobWorker


def test_worker_completes_initial_dual_channel_generation(app_services):
    _settings, database, _provider, service = app_services
    campaign, _ = service.ensure_campaign("baizhi-02")
    job_id = service.create_job(campaign["id"], "INITIAL", None, {})
    worker = JobWorker(database, service)
    worker.process(job_id)
    assert service.serialize_job(job_id)["status"] == "SUCCEEDED"
    view = service.campaign_view(campaign["id"])
    assert view["channels"]["xiaohongshu"]["draft"]["asset"]
    assert view["channels"]["general"]["draft"]["asset"]


def test_initial_job_regenerates_both_channels_when_drafts_already_exist(generated_campaign):
    _settings, database, _provider, service, campaign = generated_campaign
    before = service.campaign_view(campaign["id"])
    job_id = service.create_job(campaign["id"], "INITIAL", None, {})

    JobWorker(database, service).process(job_id)

    assert service.serialize_job(job_id)["status"] == "SUCCEEDED"
    after = service.campaign_view(campaign["id"])
    for channel in ("xiaohongshu", "general"):
        assert after["channels"][channel]["draft"]["id"] != before["channels"][channel]["draft"]["id"]
        assert after["channels"][channel]["draft"]["parent_version_id"] == before["channels"][channel]["draft"]["id"]


def test_worker_marks_provider_failure_retryable(app_services):
    _settings, database, provider, service = app_services
    campaign, _ = service.ensure_campaign("baizhi-01")
    job_id = service.create_job(campaign["id"], "INITIAL", None, {})

    def fail(*_args, **_kwargs):
        raise RuntimeError("provider unavailable")

    provider.generate_background = fail
    JobWorker(database, service).process(job_id)
    job = service.serialize_job(job_id)
    assert job["status"] == "FAILED_RETRYABLE"
    assert "provider unavailable" in job["error"]
