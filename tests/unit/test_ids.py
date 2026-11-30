import uuid

import pytest

from verity.kernel import new_id, uuid7


def test_uuid7_has_version_and_variant() -> None:
    value = uuid7()
    assert value.version == 7
    assert value.variant == uuid.RFC_4122


def test_uuid7_encodes_timestamp_and_sorts_by_time() -> None:
    earlier, later = uuid7(1_700_000_000_000), uuid7(1_700_000_000_001)
    assert earlier.int >> 80 == 1_700_000_000_000
    assert earlier < later


def test_uuid7_is_unique() -> None:
    assert len({new_id() for _ in range(10_000)}) == 10_000


def test_uuid7_rejects_out_of_range_timestamp() -> None:
    with pytest.raises(ValueError, match="out of range"):
        uuid7(1 << 48)
