import asyncio
import threading
import time

import httpx
import cv2
import numpy as np

from backend import main


def test_health_during_concurrent_analysis(monkeypatch, tmp_path):
    async def scenario():
        started = threading.Event()
        release = threading.Event()
        count = 0
        lock = threading.Lock()

        def slow_analysis(path):
            nonlocal count
            with lock:
                count += 1
                if count == 2:
                    started.set()
            if not release.wait(5):
                raise RuntimeError("test worker timed out")
            return {"test": True}

        monkeypatch.setattr(main, "UPLOADS", tmp_path)
        monkeypatch.setattr(main, "tampering_sync", slow_analysis)
        monkeypatch.setattr("backend.core.executor.ANALYSIS_MAX_WORKERS", 2)
        ok, encoded = cv2.imencode(".png", np.zeros((16, 16, 3), dtype=np.uint8))
        assert ok
        async with main.app.router.lifespan_context(main.app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
                async def upload():
                    return await client.post("/api/tampering", files={"document": ("test.png", encoded.tobytes(), "image/png")})

                tasks = [asyncio.create_task(upload()) for _ in range(2)]
                try:
                    assert await asyncio.to_thread(started.wait, 3)
                    before = time.perf_counter()
                    response = await asyncio.wait_for(client.get("/api/health"), timeout=1)
                    elapsed = time.perf_counter() - before
                    assert response.status_code == 200
                    assert response.json()["status"] == "ok"
                    assert elapsed < 1
                    assert not any(task.done() for task in tasks)
                    print(f"Health latency with two synthetic workers: {elapsed * 1000:.2f} ms")
                finally:
                    release.set()
                    responses = await asyncio.gather(*tasks)
                assert all(r.status_code == 200 and r.json() == {"test": True} for r in responses)

    asyncio.run(scenario())
