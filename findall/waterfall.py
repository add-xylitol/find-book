"""Race bounded, read-only sources. Only the caller can publish files or use a quota."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from threading import Event
from time import monotonic

import requests

from . import recovery

_POOL = ThreadPoolExecutor(8, thread_name_prefix="open-edition")


class Limited(Exception):
    reason = "limited"


class Rejected(ValueError):
    """Bounded signal for an unusable edition, without untrusted provider text."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__("no verified edition")


def check(stop):
    if stop is not None and stop.is_set():
        raise InterruptedError("a verified edition is already available")


def first_verified(job, sources, validate, *, delay=0.85, timeout=24):
    """Try one route, hedge a slow request, and advance immediately on rejection.

    A provider returns untrusted bytes. Validation is mandatory, and must raise
    for incomplete or wrong editions. No uploads, job mutation or billing on
    worker threads. Do not wait for the losing sockets when returning a winner.
    """
    stop = Event()
    pending = {}
    queue = iter(sources)
    end = monotonic() + timeout
    exhausted = False
    launch = 0
    issues = []

    def read(get):
        check(stop)
        raw = get(stop)
        check(stop)
        if not isinstance(raw, bytes) or not raw:
            raise Rejected("invalid_file")
        try:
            verified = validate(raw)
        except (ValueError, KeyError, TypeError) as exc:
            raise Rejected("invalid_file") from exc
        if not verified:
            raise Rejected("invalid_file")
        check(stop)
        return verified

    try:
        while monotonic() < end:
            if not exhausted and (
                not pending or (len(pending) < 2 and monotonic() >= launch)
            ):
                pair = next(queue, None)
                if pair is None:
                    exhausted = True
                else:
                    name, get = pair
                    job.emit("acquire", "正在获取" + name)
                    pending[_POOL.submit(read, get)] = name
                    launch = monotonic() + delay
            if not pending:
                break
            until = end if len(pending) >= 2 or exhausted else min(launch, end)
            done, _ = wait(
                pending,
                timeout=max(0, until - monotonic()),
                return_when=FIRST_COMPLETED,
            )
            for future in done:
                name = pending.pop(future)
                try:
                    value = future.result()
                except Exception as exc:
                    # An adapter or parser can fail in a provider-specific way.
                    # Isolate that one future without masking scheduler failures.
                    reason = (
                        "timeout"
                        if isinstance(exc, requests.Timeout)
                        else recovery.classify(exc)
                    )
                    issues.append(reason)
                    via = "error" if reason == "invalid_file" else reason
                else:
                    stop.set()
                    job.emit("source", name, via="live", count=1)
                    return value
                job.emit("source", name, via=via, reason=reason, count=0)
                launch = 0
        if pending:
            raise TimeoutError("source deadline")
        # A rejected file is more useful to the reader than a later generic error.
        raise Rejected(
            next(
                (
                    r
                    for r in ("storage", "invalid_file", "timeout", "limited")
                    if r in issues
                ),
                "error",
            )
        )
    finally:
        reason = "skip" if stop.is_set() else "timeout"
        stop.set()
        for future, name in pending.items():
            future.cancel()
            job.emit("source", name, via=reason, count=0)
