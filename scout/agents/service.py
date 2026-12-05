"""Khởi tạo 2 agent dùng chung trong app và nối với phần Facebook / phần tìm kiếm."""
from __future__ import annotations

import os

from .core import Agent
from .openai_client import OpenAIChat
from .poster_agent import PosterAgent
from .search_agent import SearchAgent

_agents: dict[str, Agent] = {}


def reporter(row: dict):
    from ..facebook.service import append_row
    from ..sheets.schema import AGENT
    append_row(AGENT, row)


def init(run_products, run_videos, history, conditions, start: bool = True) -> dict[str, Agent]:
    from ..facebook import service as fbs
    if _agents:
        return _agents
    llm = OpenAIChat()
    user = os.environ.get("SCOUT_USER", "")
    _agents["dang_video"] = PosterAgent(poster_factory=fbs.poster, rescan=fbs.rescan, folder_stats=fbs.folder_stats,
                                        llm=llm, reporter=reporter, user=user)
    _agents["tim_kiem"] = SearchAgent(run_products=run_products, run_videos=run_videos, history=history,
                                      conditions=conditions, llm=OpenAIChat(), reporter=reporter, user=user)
    if start:
        for a in _agents.values():
            a.start()
    return _agents


def get(agent_id: str) -> Agent:
    a = _agents.get(agent_id)
    if a is None:
        raise KeyError(agent_id)
    a.user = os.environ.get("SCOUT_USER", "")
    return a


def all_public() -> list[dict]:
    return [get(k).public() for k in _agents]
