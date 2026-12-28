"""qual-pipeline — 资质流水线（Hermes 插件）。

功能全部在桌面扩展里（``dashboard/plugin_api.py`` 提供
``/api/plugins/qual-pipeline/*`` 路由，干活的核心是 ``engine/qual_engine.py``，
与 DSH 版共用同一份内核）。
``register()`` 的存在只是为了让引擎有标准加载入口；它不注册任何工具或钩子。
"""

from __future__ import annotations


def register(ctx) -> None:  # noqa: ARG001 — dashboard-only plugin
    return None
