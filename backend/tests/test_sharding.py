import pytest

from tests.sharding import assign_files, parse_shard, select_shard


class _Item:
    def __init__(self, nodeid):
        self.nodeid = nodeid


def _items():
    files = {"tests/a.py": 7, "tests/b.py": 5, "tests/c.py": 4, "tests/d.py": 3, "tests/e.py": 1}
    return [_Item(f"{path}::test_{i}") for path, count in files.items() for i in range(count)]


def test_sharding_off_keeps_everything():
    items = _items()
    kept, deselected = select_shard(items, "")
    assert kept == items and deselected == []


def test_every_test_runs_in_exactly_one_shard_and_files_stay_together():
    items = _items()
    seen = []
    for index in range(1, 4):
        kept, deselected = select_shard(items, f"{index}/3")
        assert len(kept) + len(deselected) == len(items)
        seen.extend(item.nodeid for item in kept)
        files = {item.nodeid.split("::")[0] for item in kept}
        others = {item.nodeid.split("::")[0] for item in deselected}
        assert not files & others
    assert sorted(seen) == sorted(item.nodeid for item in items)


def test_assignment_is_deterministic_and_balanced():
    counts = {"tests/a.py": 7, "tests/b.py": 5, "tests/c.py": 4, "tests/d.py": 3, "tests/e.py": 1}
    first = assign_files(counts, 3)
    assert first == assign_files(dict(reversed(list(counts.items()))), 3)
    loads = [sum(n for path, n in counts.items() if first[path] == shard) for shard in (1, 2, 3)]
    assert max(loads) - min(loads) <= max(counts.values())


@pytest.mark.parametrize("value", ["0/3", "4/3", "x/3", "3", "1/0"])
def test_invalid_shard_values_stop_the_run(value):
    with pytest.raises(ValueError):
        parse_shard(value)
