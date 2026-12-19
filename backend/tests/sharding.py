"""Deterministic test sharding for parallel CI jobs.

CI sets JASPEN_TEST_SHARD="<index>/<total>" (1-based) on each parallel job.
Whole test files stay together, so module- and session-scoped fixtures keep
their usual scope. Files are assigned largest first to the least-loaded shard
(by test count), which gives every shard a similar share and the same answer
on every machine. Every collected test runs in exactly one shard.
"""
import os

ENV_VAR = "JASPEN_TEST_SHARD"


def parse_shard(value):
    """Return (index, total) from "i/n", or None when sharding is off."""
    if not value:
        return None
    try:
        index_text, total_text = value.split("/", 1)
        index, total = int(index_text), int(total_text)
    except ValueError as exc:
        raise ValueError(f"{ENV_VAR} must look like 2/6, got {value!r}") from exc
    if total < 1 or not 1 <= index <= total:
        raise ValueError(f"{ENV_VAR} index must be between 1 and the total, got {value!r}")
    return index, total


def assign_files(counts, total):
    """Map each file to a shard number (1..total), balancing test counts."""
    loads = [0] * total
    assignment = {}
    for path in sorted(counts, key=lambda p: (-counts[p], p)):
        shard = min(range(total), key=lambda i: (loads[i], i))
        assignment[path] = shard + 1
        loads[shard] += counts[path]
    return assignment


def select_shard(items, value):
    """Split items into (kept, deselected) for the shard named by value."""
    shard = parse_shard(value)
    if shard is None:
        return list(items), []
    index, total = shard
    counts = {}
    for item in items:
        path = item.nodeid.split("::", 1)[0]
        counts[path] = counts.get(path, 0) + 1
    assignment = assign_files(counts, total)
    kept, deselected = [], []
    for item in items:
        target = kept if assignment[item.nodeid.split("::", 1)[0]] == index else deselected
        target.append(item)
    return kept, deselected


def shard_from_environment():
    return os.environ.get(ENV_VAR, "").strip()
