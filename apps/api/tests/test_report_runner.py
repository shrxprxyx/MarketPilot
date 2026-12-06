"""Building a report (Part 4e): the snapshot, its plain summary, progress, and that a failed or
cancelled build keeps no body. The seeded months come from test_report_sections."""

import asyncio
from datetime import date
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select, update

import app.db.engine as db_engine
from app.db.rls import set_rls_context
from app.models.job import Job
from app.models.report import Report
from app.reports import runner, snapshot
from app.reports.compare import compare
from app.reports.snapshot import summary_sentences
from tests.test_report_sections import _cleanup  # noqa: F401  (autouse: clears the seed)
from tests.test_report_sections import world as seeded_world  # noqa: F401

World = tuple[UUID, UUID, UUID]


@pytest.fixture
def world(request: pytest.FixtureRequest) -> World:
    seeded: World = request.getfixturevalue("seeded_world")
    return seeded


def _make(world: World, sections: list[str], *, job_status: str = "queued") -> tuple[UUID, UUID]:
    async def _go() -> tuple[UUID, UUID]:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=world[0], user_id=None)
            report = Report(
                tenant_id=world[0], client_id=world[1], period_start=date(2026, 3, 1),
                period_end=date(2026, 3, 31), sections=sections,
            )
            s.add(report)
            await s.flush()
            job = Job(
                tenant_id=world[0], type=runner.REPORT_JOB, status=job_status,
                payload={"report_id": str(report.id)},
            )
            s.add(job)
            await s.flush()
            report.job_id = job.id
            await s.commit()
            return report.id, job.id

    return asyncio.run(_go())


def _run(world: World, job_id: UUID) -> None:
    async def _go() -> None:
        async with db_engine.AsyncSessionLocal() as s:
            await runner.run_report_job(s, world[0], job_id)

    asyncio.run(_go())


def _state(world: World, report_id: UUID, job_id: UUID) -> tuple[Report, Job]:
    async def _go() -> tuple[Report, Job]:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=world[0], user_id=None)
            report = await s.scalar(select(Report).where(Report.id == report_id))
            job = await s.scalar(select(Job).where(Job.id == job_id))
            assert report is not None and job is not None
            return report, job

    return asyncio.run(_go())


async def _cancel(world: World, job_id: UUID) -> None:
    async with db_engine.AsyncSessionLocal() as s:
        await set_rls_context(s, tenant_id=world[0], user_id=None)
        await s.execute(update(Job).where(Job.id == job_id).values(status="cancelled"))
        await s.commit()


ALL = list(snapshot.SECTION_NAMES)


def test_every_section_is_built_in_order_and_the_job_reports_success(world: World) -> None:
    report_id, job_id = _make(world, ALL)
    _run(world, job_id)
    report, job = _state(world, report_id, job_id)
    assert report.status == "ready"
    data = report.data
    assert data["sections"] == ["summary", "audit", "social", "content", "tasks", "next_month"]
    assert data["client"]["name"] == "Full" and data["period"]["previous_start"] == "2026-02-01"
    assert data["audit"]["latest"] == 90
    # Google is not linked to this client: left out, named in the warnings, never zeros.
    assert "traffic" not in data and "search" not in data
    assert sum("omitted" in w for w in data["warnings"]) == 2
    sentences = data["summary"]["sentences"]
    assert "Website audit score up 12.5% to 90 (was 80)." in sentences
    assert "Tasks completed up 100% to 2 (was 1)." in sentences
    assert (job.status, job.progress, job.result_ref) == (
        "succeeded", 100, {"report_id": str(report_id)}
    )


def test_only_the_selected_sections_are_stored(world: World) -> None:
    report_id, job_id = _make(world, ["tasks", "audit"])
    _run(world, job_id)
    data = _state(world, report_id, job_id)[0].data
    assert data["sections"] == ["audit", "tasks"]  # snapshot order, not request order
    assert not {"summary", "social", "content", "next_month"} & set(data)


def test_a_job_cancelled_before_it_starts_stores_no_body(world: World) -> None:
    report_id, job_id = _make(world, ALL, job_status="cancelled")
    _run(world, job_id)
    report, job = _state(world, report_id, job_id)
    assert (report.status, report.data, job.status) == ("failed", {}, "cancelled")


def test_a_job_cancelled_part_way_stops_and_stores_no_body(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    report_id, job_id = _make(world, ["audit", "tasks"])
    real = snapshot._OWN["audit"]

    async def cancelling(*args: Any) -> Any:
        await _cancel(world, job_id)  # the user cancels while the audit section is being built
        return await real(*args)

    monkeypatch.setitem(snapshot._OWN, "audit", cancelling)
    _run(world, job_id)
    report, job = _state(world, report_id, job_id)
    assert (report.status, report.data, job.status) == ("failed", {}, "cancelled")


def test_a_crash_fails_the_report_with_no_body_and_a_plain_error(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    report_id, job_id = _make(world, ["audit", "tasks"])

    async def boom(*args: Any) -> Any:
        raise RuntimeError("secret internals")

    monkeypatch.setitem(snapshot._OWN, "tasks", boom)
    _run(world, job_id)
    report, job = _state(world, report_id, job_id)
    assert (report.status, report.data, job.status) == ("failed", {}, "failed")
    assert job.error is not None and "secret internals" not in job.error


def test_a_job_that_already_ran_is_not_run_again(world: World) -> None:
    report_id, job_id = _make(world, ["audit"])
    _run(world, job_id)
    first = _state(world, report_id, job_id)[0].data["generated_at"]
    _run(world, job_id)  # a redelivered task
    assert _state(world, report_id, job_id)[0].data["generated_at"] == first


class TestSummarySentences:
    def test_direction_percent_and_both_numbers(self) -> None:
        data = {"tasks": {"completed": compare(2, 4)}}
        assert summary_sentences(data) == ["Tasks completed down 50% to 2 (was 4)."]

    def test_unchanged_and_a_previous_of_zero(self) -> None:
        data = {"content": {"counts": {"created": compare(3, 3), "published": compare(2, 0)}}}
        assert summary_sentences(data) == [
            "Content created was unchanged at 3.", "Content published is 2, from 0.",
        ]

    def test_a_missing_month_or_section_gives_no_sentence(self) -> None:
        data = {"traffic": {"deltas": {"sessions": compare(5, None), "users": compare(None, 2)}}}
        assert summary_sentences(data) == []
        assert summary_sentences({}) == []

    def test_thousands_and_decimals_read_plainly(self) -> None:
        data = {"traffic": {"deltas": {"sessions": compare(1820, 1620)}}}
        assert summary_sentences(data) == ["Sessions up 12.3% to 1,820 (was 1,620)."]
