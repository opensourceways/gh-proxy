# -*- coding: utf-8 -*-
"""gh-proxy 单测公共设施。

`app/main.py` 在 import 阶段就会 requests.get 拉首页与 favicon（ASSET_URL），
测试环境不能依赖外网，因此先在 conftest 里桩掉 requests.get，再导入模块。
"""

# Standard Library
import sys
from pathlib import Path

# Third Party Libraries
import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class _ImportTimeResponse:
    """只用于 import 阶段的占位响应，不参与任何断言。"""

    text = "<html><body>gh-proxy index</body></html>"
    content = b"\x00\x01favicon"


_original_get = requests.get
requests.get = lambda *args, **kwargs: _ImportTimeResponse()
try:
    from app import main as ghproxy  # noqa: E402  pylint: disable=wrong-import-position
finally:
    requests.get = _original_get


@pytest.fixture
def client():
    ghproxy.app.config.update(TESTING=True)
    return ghproxy.app.test_client()


@pytest.fixture
def gh(monkeypatch):
    """每个用例都从干净的访问控制状态开始。"""
    monkeypatch.setattr(ghproxy, "white_list", [])
    monkeypatch.setattr(ghproxy, "black_list", [])
    monkeypatch.setattr(ghproxy, "pass_list", [])
    monkeypatch.setattr(ghproxy, "jsdelivr", 0)
    return ghproxy
