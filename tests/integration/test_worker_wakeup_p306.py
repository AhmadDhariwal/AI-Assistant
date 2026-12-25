"""Event-driven worker: no lost wakeups, prompt stop and shutdown, no extra lock coupling."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from threading import Event, Thread
from time import monotonic

from test_p107_runtime import AT, _loop, make_worker, submit

from ai_assistant.runtime.worker import Worker
from ai_assistant.storage.database import Database

# The idle fallback is 30 s, so anything finishing inside this bound was woken by an event.
PROMPT = 5.0


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(PROMPT):
        while not condition():
            await asyncio.sleep(0.005)


async def idle(worker: Worker) -> None:
    """Return once the worker is parked on its event with nothing left to do."""
    reads = 0
    original = worker.db.read

    def counted(operation):  # type: ignore[no-untyped-def]
        nonlocal reads
        reads += 1
        return original(operation)

    worker.db.read = counted  # type: ignore[method-assign]
    try:
        async with asyncio.timeout(PROMPT):
            while True:
                before = reads
                await asyncio.sleep(0.25)
                if reads == before:
                    return
    finally:
        worker.db.read = original  # type: ignore[method-assign]


def running(body: Callable[[Worker, object], Awaitable[None]], **options: object) -> None:
    async def main(db: Database) -> None:
        worker, controls = make_worker(db, **options)  # type: ignore[arg-type]
        job = asyncio.create_task(worker.run())
        try:
            await idle(worker)
            await body(worker, controls)
        finally:
            started = monotonic()
            with worker.gate.lock:
                worker.gate.closing = True
                worker.gate.signal()
            await asyncio.wait_for(job, PROMPT)
            assert monotonic() - started < PROMPT
            assert not worker.gate._wake_targets  # The listener is removed on exit.

    with Database.open() as db, asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(main(db))


def test_every_commit_from_another_thread_wakes_an_idle_worker() -> None:
    async def body(worker: Worker, _: object) -> None:
        for _round in range(20):
            identifier = await asyncio.to_thread(submit, worker)
            await until(
                lambda task=identifier: worker.tasks.detail("owner", task)[0].status == "SUCCEEDED"
            )

    running(body)


def test_concurrent_submissions_all_finish() -> None:
    async def body(worker: Worker, _: object) -> None:
        tasks = await asyncio.gather(*(asyncio.to_thread(submit, worker) for _ in range(16)))
        await until(
            lambda: all(worker.tasks.detail("owner", t)[0].status == "SUCCEEDED" for t in tasks)
        )

    running(body)


def test_emergency_stop_cleans_up_waiting_work_and_reset_resumes() -> None:
    async def body(worker: Worker, controls) -> None:  # type: ignore[no-untyped-def]
        waiting = submit(worker)
        await until(lambda: worker.tasks.detail("owner", waiting)[0].status == "AWAITING_APPROVAL")
        control, *_ = await asyncio.to_thread(
            controls.stop, "owner", activate=True, generation=None
        )
        await until(lambda: worker.tasks.detail("owner", waiting)[0].status == "CANCELLED")
        await asyncio.to_thread(
            controls.stop, "owner", activate=False, generation=control.generation
        )
        resumed = submit(worker, "second")
        await until(lambda: worker.tasks.detail("owner", resumed)[0].status == "SUCCEEDED")

    running(body, risk="R3")


def test_deadline_expires_without_any_further_write() -> None:
    now = [AT]

    async def body(worker: Worker, _: object) -> None:
        waiting = submit(worker)
        await until(lambda: worker.tasks.detail("owner", waiting)[0].status == "AWAITING_APPROVAL")
        now[0] = AT + timedelta(minutes=11)
        await until(lambda: worker.tasks.detail("owner", waiting)[0].status == "FAILED")

    running(body, risk="R3", clock=lambda: now[0])


def test_storage_commit_does_not_wait_for_the_execution_gate() -> None:
    """A thread may hold the gate while another commits; the commit must still return."""
    with Database.open() as db:
        gate = db.execution_gate
        held, release, written = Event(), Event(), Event()

        def hold() -> None:
            with gate.lock:
                held.set()
                release.wait(PROMPT)

        def write() -> None:
            db.write(lambda c: c.execute("SELECT 1").fetchone())
            written.set()

        threads = [Thread(target=hold), Thread(target=write)]
        threads[0].start()
        try:
            assert held.wait(PROMPT)
            threads[1].start()
            assert written.wait(PROMPT / 2)
        finally:
            release.set()
            for thread in threads:
                if thread.ident is not None:
                    thread.join()
