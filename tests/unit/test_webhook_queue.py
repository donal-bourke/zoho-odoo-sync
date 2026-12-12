"""Durable webhook job queue: dedup, backoff, dead-letter, crash recovery."""

import pytest

from zoho_odoo_sync.webhook.queue import MAX_ATTEMPTS, JobQueue, backoff


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def queue(tmp_path, clock):
    q = JobQueue(tmp_path / "q.sqlite3", clock=clock)
    yield q
    q.close()


def test_duplicate_webhooks_make_one_pending_job(queue):
    queue.enqueue("items", "1")
    queue.enqueue("items", "1")
    queue.enqueue("contacts", "1")  # same id, other entity: separate job
    assert queue.counts()["pending"] == 2


def test_claim_marks_running_and_webhook_during_run_queues_again(queue):
    queue.enqueue("items", "1")
    job = queue.claim()
    assert (job.entity, job.zoho_id, job.attempts) == ("items", "1", 0)
    assert queue.claim() is None
    queue.enqueue("items", "1")  # changed again while syncing: must not be lost
    queue.done(job)
    assert queue.counts() == {"pending": 1, "running": 0, "done": 1, "dead": 0}


def test_backoff_doubles_and_caps():
    assert [backoff(n) for n in (1, 2, 3, 4)] == [30, 60, 120, 240]
    assert backoff(50) == 3600


def test_failure_retries_after_backoff_then_dead_letters(queue, clock):
    queue.enqueue("items", "1")
    for attempt in range(1, MAX_ATTEMPTS):
        job = queue.claim()
        assert job.attempts == attempt - 1
        assert queue.failed(job, f"boom {attempt}") == "pending"
        assert queue.claim() is None  # not due yet
        clock.now += backoff(attempt)
    job = queue.claim()
    assert queue.failed(job, "boom last") == "dead"
    assert queue.dead() == [(job.id, "items", "1", MAX_ATTEMPTS, "boom last")]


def test_permanent_failure_dead_letters_at_once(queue):
    queue.enqueue("items", "9")
    assert queue.failed(queue.claim(), "not found", permanent=True) == "dead"
    assert queue.counts()["dead"] == 1


def test_failed_job_superseded_by_newer_webhook(queue):
    queue.enqueue("items", "1")
    job = queue.claim()
    queue.enqueue("items", "1")
    assert queue.failed(job, "boom") == "superseded"
    assert queue.counts() == {"pending": 1, "running": 0, "done": 1, "dead": 0}


def test_recover_requeues_running_and_survives_restart(tmp_path, clock):
    path = tmp_path / "q.sqlite3"
    q = JobQueue(path, clock=clock)
    q.enqueue("items", "1")
    q.enqueue("items", "2")
    q.claim()  # process "crashes" with job 1 running
    q.close()

    q = JobQueue(path, clock=clock)
    assert q.recover() == 1
    assert q.counts()["pending"] == 2
    q.close()


def test_recover_drops_running_duplicate_of_pending(queue):
    queue.enqueue("items", "1")
    queue.claim()
    queue.enqueue("items", "1")
    assert queue.recover() == 1
    assert queue.counts() == {"pending": 1, "running": 0, "done": 1, "dead": 0}


def test_recover_prunes_old_done_jobs(queue, clock):
    queue.enqueue("items", "1")
    queue.done(queue.claim())
    clock.now += 31 * 86400
    queue.recover()
    assert queue.counts()["done"] == 0


def test_retry_dead_requeues(queue):
    queue.enqueue("items", "1")
    queue.failed(queue.claim(), "bad", permanent=True)
    assert queue.retry_dead() == 1
    assert queue.dead() == []
    assert queue.claim().zoho_id == "1"
