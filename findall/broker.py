"""Short-lived request queue used by outbound workers."""

import secrets
import threading
import time
from queue import Empty, Full, Queue


class Broker:
    def __init__(self):
        self.queue = Queue(30)
        self.pending = {}
        self.lock = threading.Lock()
        self.seen = -100.0

    def ask(
        self, packet, timeout=23, *, context=None, ack_timeout=None, idle_timeout=None
    ):
        """Only requeue *unacknowledged* work. A late first worker cannot start it."""
        end = time.monotonic() + timeout
        for _ in range(3 if ack_timeout else 1):
            uid = secrets.token_hex(16)
            job = dict(
                ready=threading.Event(),
                ack=threading.Event(),
                input=packet,
                context=context,
                active_at=time.monotonic(),
            )
            with self.lock:
                if time.monotonic() - self.seen > 42 or len(self.pending) >= 24:
                    return None
                self.pending[uid] = job
            try:
                self.queue.put_nowait(uid)
                if ack_timeout:
                    job["ack"].wait(max(0, min(ack_timeout, end - time.monotonic())))
                    with self.lock:
                        if not job["ack"].is_set():
                            self.pending.pop(uid, None)
                            if time.monotonic() >= end:
                                return None
                            continue
                while True:
                    with self.lock:
                        if job["ready"].is_set():
                            return job.get("output")
                        until = (
                            min(end, job["active_at"] + idle_timeout)
                            if idle_timeout
                            else end
                        )
                        remaining = until - time.monotonic()
                        if remaining <= 0:
                            self.pending.pop(uid, None)
                            return None
                    job["ready"].wait(remaining)
            except Full:
                return None
            finally:
                with self.lock:
                    self.pending.pop(uid, None)

    def take(self, seconds=7):
        self.seen = time.monotonic()
        end = self.seen + seconds
        while True:
            try:
                uid = self.queue.get(timeout=max(0, end - time.monotonic()))
            except Empty:
                return b""
            with self.lock:
                job = self.pending.get(uid)
                if job:
                    return uid.encode() + job.pop("input")

    def active(self, uid):
        """Only a claimed, still-pending request can receive progress or files."""
        with self.lock:
            job = self.pending.get(uid)
            if job and "input" not in job and not job["ready"].is_set():
                job["active_at"] = time.monotonic()
                job["ack"].set()
                return job.get("context")

    def finish(self, uid, packet):
        with self.lock:
            job = self.pending.get(uid)
            if not job or "input" in job or job["ready"].is_set():
                return False
            job["output"] = packet
            job["ack"].set()
            job["ready"].set()
            return True
