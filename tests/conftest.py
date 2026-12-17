import pytest

from tests.fake_cloud import FakeCloud


@pytest.fixture
def fake_cloud():
    c = FakeCloud()
    yield c
    c.close()
