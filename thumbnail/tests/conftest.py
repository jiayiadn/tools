import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import make_fixtures  # noqa: E402


@pytest.fixture(scope="session")
def fixtures(tmp_path_factory) -> dict[str, Path]:
    outdir = tmp_path_factory.mktemp("fixtures")
    return make_fixtures.build(outdir)


@pytest.fixture(scope="session")
def outdir(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("thumbs")
    return d
