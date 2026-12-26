import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import partial

from backend.core.config import ANALYSIS_MAX_WORKERS


@asynccontextmanager
async def analysis_lifespan(app):
    pool = ThreadPoolExecutor(max_workers=ANALYSIS_MAX_WORKERS)
    app.state.analysis_pool = pool
    app.state.analysis_slots = asyncio.Semaphore(ANALYSIS_MAX_WORKERS)
    app.state.submission_lock = asyncio.Lock()
    app.state.job_tasks = set()
    try:
        yield
    finally:
        await asyncio.to_thread(pool.shutdown, wait=True)


async def run_analysis(app, function, *args):
    """Keep capacity occupied until the actual thread finishes, even on cancellation."""
    slots = app.state.analysis_slots
    await slots.acquire()
    try:
        future = asyncio.get_running_loop().run_in_executor(
            app.state.analysis_pool, partial(function, *args)
        )
    except BaseException:
        slots.release()
        raise
    future.add_done_callback(lambda _: slots.release())
    return await asyncio.shield(future)
