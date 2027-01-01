import pytest


class Reply:
    def __init__(self, registers=None):
        self.registers = registers

    def isError(self):
        return self.registers is None


class FakeUnit:
    """Every register holds its own address. Reads of more than max_count fail."""

    def __init__(self, max_count=125, silent=False):
        self.max_count, self.silent, self.reads = max_count, silent, []

    def read_holding_registers(self, address, count, device_id):
        self.reads.append((address, count))
        if count > self.max_count:
            if self.silent:
                raise TimeoutError
            return Reply()
        return Reply(list(range(address, address + count)))


@pytest.mark.parametrize("gap", [0, 10, 1000])
def test_every_register_is_read_once(mod, gap):
    reads = mod.plan_reads(gap)
    covered = [a for start, count in reads for a in range(start, start + count)]
    assert len(covered) == len(set(covered))
    assert set(mod.REGISTER_MAP) <= set(covered)
    assert all(count <= 125 for _, count in reads)


def test_without_gaps_only_listed_registers_are_read(mod):
    assert sum(count for _, count in mod.plan_reads(0)) == len(mod.REGISTER_MAP)


def test_gaps_mean_fewer_requests(mod):
    assert len(mod.plan_reads(mod.MAX_GAP)) < len(mod.plan_reads(0))


def test_values_end_up_at_the_right_address(mod):
    mod.Poller().poll(FakeUnit())
    assert mod.cache == {a: a for a in mod.REGISTER_MAP}


@pytest.mark.parametrize("silent", [False, True])
def test_falls_back_when_long_reads_fail(mod, silent):
    longest = max(count for _, count in mod.plan_reads(0))
    unit, poller = FakeUnit(max_count=longest, silent=silent), mod.Poller()
    try:
        poller.poll(unit)
    except TimeoutError:
        pass
    unit.reads.clear()
    poller.poll(unit)
    assert unit.reads == mod.plan_reads(0)
    assert set(mod.cache) == set(mod.REGISTER_MAP)


def test_one_failure_later_does_not_disable_gaps(mod):
    poller = mod.Poller()
    poller.poll(FakeUnit())
    poller.poll(FakeUnit(max_count=0))
    assert poller.max_gap == mod.MAX_GAP


def test_settles_without_gaps_after_a_second_try(mod):
    unit, poller = FakeUnit(max_count=max(count for _, count in mod.plan_reads(0))), mod.Poller()
    for _ in range(4):
        poller.poll(unit)
    assert (poller.max_gap, poller.proven) == (0, True)


def test_gaps_are_used_again_when_the_unit_was_just_off(mod):
    poller = mod.Poller()
    poller.poll(FakeUnit(max_count=0))
    poller.poll(FakeUnit())
    poller.poll(FakeUnit())
    assert (poller.max_gap, poller.proven) == (mod.MAX_GAP, True)


def test_incomplete_read_does_not_count_as_fresh(mod, monkeypatch):
    monkeypatch.setattr(mod, "last_read", None)
    mod.Poller().poll(FakeUnit(max_count=5))
    assert mod.last_read is None
    mod.Poller().poll(FakeUnit())
    assert mod.last_read is not None
