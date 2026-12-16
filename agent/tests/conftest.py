"""
pytest 公共夹具。

测试使用独立的 MySQL 库 wingdesk_test（每次需要时从 data/airline/*.json 重新导入），不会动正式库 wingdesk。
运行：在项目根目录执行  pytest agent/tests -q
"""

import sys
from pathlib import Path

import pytest

TEST_DB = "wingdesk_test"

AGENT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AGENT_DIR.parent / "app"))
sys.path.insert(0, str(AGENT_DIR))
sys.path.insert(0, str(AGENT_DIR / "database"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from import_airline import import_all                        # noqa: E402
from backends.mysql_backend import MySQLBackend


@pytest.fixture(scope="session")
def _imported_once():
    assert import_all(TEST_DB, verbose=False)


@pytest.fixture(scope="session")
def backend(_imported_once):
    db = MySQLBackend(TEST_DB)
    yield db
    db._pool.close()


@pytest.fixture()
def rw(backend):
    assert import_all(TEST_DB, verbose=False)
    return backend
