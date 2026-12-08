"""Says what held the panel up. Every page and every server check share one thread, so
anything slow on it makes every page wait. When that thread hasn't come back for a while,
this logs the line it was stuck on, once per hold-up."""
import asyncio
import logging
import sys
import threading
import time
import traceback

log = logging.getLogger("panel.stall")


class Watchdog:
    def __init__(self, after=2.0, tick=0.25):
        self.after, self.tick = after, tick
        self.beat = time.monotonic()
        self.thread_id = None
        self.stop = threading.Event()

    async def heartbeat(self):
        while not self.stop.is_set():
            self.beat = time.monotonic()
            await asyncio.sleep(self.tick)

    def watch(self):
        reported = None
        while not self.stop.wait(self.tick):
            held = time.monotonic() - self.beat
            if held < self.after:
                reported = None
                continue
            if reported == self.beat:
                continue
            reported = self.beat
            frame = sys._current_frames().get(self.thread_id)
            if frame is None:
                continue
            stack = "".join(traceback.format_stack(frame, limit=12))
            log.warning("panel held up over %.0fs, at:\n%s", held, stack)

    def start(self):
        self.thread_id = threading.get_ident()
        self.beat = time.monotonic()
        task = asyncio.create_task(self.heartbeat())
        threading.Thread(target=self.watch, name="stall-watchdog", daemon=True).start()
        return task
