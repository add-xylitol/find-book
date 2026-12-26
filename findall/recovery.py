"""Finite failure vocabulary for workers, readers and aggregate reporting.

A missing book, an interrupted catalogue lookup, and a rejected file require
different next steps. Do not send exception messages or provider details.
"""

import errno
from zipfile import BadZipFile

from .engine import result

CHECKS = {
    "wrong_edition": "文件里的书名、作者或分册和所选版本对不上。请换一个版本。",
    "scan_unclear": "这份扫描件的文字太少，没能核实正文。请换一个版本。",
    "wrong_language": "这份文件里没有核实到足够的中文正文。请换一个版本。",
    "incomplete_file": "这份文件不完整，或有页面、章节无法读取。请换一个版本或重新查找。",
    "unsafe_file": "这份文件包含脚本或内嵌附件，无法安全交付。请换一个版本。",
}

MESSAGES = {
    **CHECKS,
    "model": "这次没能识别线索。可以补充书名、作者或人物名，也可以重试。",
    "catalog": "书目还没查完，暂时无法确定有没有这本书。请稍后重试。",
    "offline": "取书服务暂时离线，恢复后可以再试。",
    "login": "书库的登录已过期。恢复登录后，可以继续取书。",
    "busy": "现在排队的人比较多，请稍后再试。",
    "limited": "取书次数暂时受限，请稍后再试。",
    "timeout": "这次等待时间过长，文件还没准备好。请稍后重试。",
    "stalled": "已匹配版本，但文件传输中断。重试时会先核对已有记录。",
    "too_large": "这份文件超过 181 MB 的单文件上限，请换一个较小的版本。",
    "upload_failed": "已找到文件，但未能完整传到网站。请重试，系统会先检查已保存的文件。",
    "invalid_file": "这份文件无法核实，可能已损坏或需要密码。请换一个版本或重新查找。",
    "storage": "服务暂时无法保存文件，请稍后再试。",
    "error": "这次没能取回完整文件，请稍后重试。",
    "unavailable": "查到书目了，但暂时取不到完整文件。可以换一个版本。",
    "interrupted": "查找意外中断了，请重试。",
}
WORKER_ISSUES = frozenset(
    {
        "offline",
        "busy",
        "limited",
        "timeout",
        "stalled",
        "too_large",
        "upload_failed",
        "invalid_file",
        "storage",
        "error",
    }
)
ISSUES = WORKER_ISSUES | {"budget", "cooldown", "login"}
FILE_STAGES = (
    "acquire_issue",
    "public_issue",
    "file_issue",
    "official_issue",
    "render_issue",
    "early_issue",
    "supplement_error",
)


def classify(exc, default="error"):
    reason = getattr(exc, "reason", None)
    if isinstance(reason, str) and reason in WORKER_ISSUES:
        return reason
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, OSError) and exc.errno in {
        errno.ENOSPC,
        errno.EDQUOT,
        errno.EROFS,
    }:
        return "storage"
    if isinstance(exc, BadZipFile):
        return "invalid_file"
    return default


def retry(reason, fmt=""):
    reason = {"budget": "timeout", "cooldown": "limited"}.get(reason, reason)
    if reason not in MESSAGES:
        reason = "error"
    fields = dict(reason=reason, requested=fmt)
    if reason in ("model", "catalog"):
        fields["hintIssue"] = True
    return result("retry", MESSAGES[reason], **fields)


def source_failed(job):
    return any(e.get("via") in ISSUES for e in job.events if e["stage"] == "source")


def transfer_failure(job, issue, fmt):
    if issue == "invalid_file" and job.metrics.get("validation") in CHECKS:
        return retry(job.metrics["validation"], fmt)
    if issue not in ("error", "missing"):
        return retry(issue, fmt)
    failed = retry("unavailable", fmt)
    count = job.metrics.get("archive_attempts", 0)
    if count:
        failed["message"] = (
            f"已尝试 {count} 次，暂时没能完整取回文件。可以换版本或重新查找。"
        )
    if job.metrics.get("client_attempted"):
        failed["message"] = (
            "已匹配版本，但没有收到完整文件。为避免重复使用额度，已停止自动取书。"
        )
    return failed


def unresolved(job, answer, fmt, isbn):
    """Use the furthest actionable failure. Optional metadata never vetoes a file."""
    for key in FILE_STAGES:
        if job.metrics.get(key):
            if key == "acquire_issue" and (
                job.metrics.get("archive_attempts")
                or job.metrics.get("client_attempted")
                or job.metrics.get("client_joined")
                or job.metrics.get("validation")
            ):
                return transfer_failure(job, job.metrics[key], fmt)
            return retry(job.metrics[key], fmt)
    if (
        job.metrics.get("fallback")
        and not answer.get("items")
        and not job.selected
        and not isbn
    ):
        return retry("model", fmt)
    if answer["state"] == "retry" or (
        not answer.get("items") and not job.selected and source_failed(job)
    ):
        return retry("catalog", fmt)
