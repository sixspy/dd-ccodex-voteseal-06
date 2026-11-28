"""测试库隔离：每个测试模块独占一个 sqlite 文件。

现有用例在导入期设置 db.DB_PATH，但 pytest 会先收集全部模块再执行，
模块间会互相覆盖全局 DB_PATH。此 autouse 夹具在模块级重新钉住路径并重建库，
保证每个模块的测试互不串库。
"""
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True, scope="module")
def _isolated_db(request):
    import db as dbmod

    stem = request.module.__name__.split(".")[-1]
    path = ROOT / "data" / f"test_{stem}.db"
    dbmod.DB_PATH = path
    if path.exists():
        path.unlink()
    dbmod.init_db()
    yield
