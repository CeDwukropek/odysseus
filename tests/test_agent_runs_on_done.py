import asyncio

from src import agent_runs


async def _gen(events, block=None):
    for ev in events:
        yield ev
    if block is not None:
        await block.wait()


def _run(coro):
    return asyncio.run(asyncio.wait_for(coro, 5))


def test_on_done_fires_once_after_a_normal_finish():
    called = []

    async def scenario():
        run = agent_runs.start("s-done", _gen(["data: a\n\n", "data: [DONE]\n\n"]), lambda: called.append(1))
        await run.task
        for _ in range(100):  # the push runs in a thread after the drain
            if called:
                break
            await asyncio.sleep(0.01)
        return run.status

    assert _run(scenario()) == "done"
    assert called == [1]


def test_on_done_skipped_when_stopped_or_failed():
    called = []

    async def failing():
        yield "data: a\n\n"
        raise RuntimeError("model died")

    async def scenario():
        stopped = agent_runs.start("s-stop", _gen(["data: a\n\n"], asyncio.Event()), lambda: called.append("stop"))
        await asyncio.sleep(0.05)
        assert agent_runs.stop("s-stop", stopped.run_id)
        failed = agent_runs.start("s-fail", failing(), lambda: called.append("fail"))
        await asyncio.gather(stopped.task, failed.task, return_exceptions=True)
        await asyncio.sleep(0.1)
        return stopped.status, failed.status

    assert _run(scenario()) == ("stopped", "error")
    assert called == []


def test_on_done_error_does_not_break_the_run():
    def boom():
        raise RuntimeError("push service down")

    async def scenario():
        run = agent_runs.start("s-boom", _gen(["data: [DONE]\n\n"]), boom)
        await run.task
        await asyncio.sleep(0.1)
        return run.status, [ev async for ev in agent_runs.subscribe("s-boom")]

    status, replay = _run(scenario())
    assert status == "done" and replay == ["data: [DONE]\n\n"]
