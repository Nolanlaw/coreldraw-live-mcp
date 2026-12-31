"""Provider selection and the public signage agent API."""

import sys
import types
from typing import Callable, Literal, Optional, get_type_hints

from . import agent_tasks, anthropic_turns, openai_turns, tool_registry
from .agent_tasks import AgentTasks, get_system_prompt
from .anthropic_turns import AnthropicTurns
from .openai_turns import OpenAITurns
from .tool_registry import (
    Path, _TOOL_REGISTRY, _build_tool_def_anthropic, _build_tool_def_openai,
    _execute_tool, _execute_with_preview, _read_image_base64, _register_tools,
    base64, inspect, json, logger, logging, os,
)


class SignageAgent(AgentTasks, AnthropicTurns, OpenAITurns):
    """标识行业自动化设计 Agent

    Args:
        provider: "anthropic" (默认) 或 "openai"
        model: 模型名称。Anthropic 例 "claude-sonnet-4-6";
               OpenAI 兼容例 "deepseek-chat" / "qwen-max" / "gpt-4o"
        api_key: API Key。Anthropic 默认读 ANTHROPIC_API_KEY，
                 OpenAI 兼容默认读 OPENAI_API_KEY 或 DASHSCOPE_API_KEY
        base_url: OpenAI 兼容 API 地址。
                  DeepSeek: https://api.deepseek.com
                  千问: https://dashscope.aliyuncs.com/compatible-mode/v1
                  通用: 任意 OpenAI 兼容 endpoint
    """

    def __init__(
        self,
        provider: Literal["anthropic", "openai"] = "anthropic",
        model: str = "",
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
    ):
        self.provider = provider
        self.model = model or self._default_model()
        self.api_key = api_key or self._resolve_api_key()
        self.base_url = base_url
        self.tools: list[dict] = []
        self._client = None
        self._init_tools()

    def _default_model(self) -> str:
        if self.provider == "anthropic":
            return "claude-sonnet-4-6"
        return "deepseek-chat"

    def _resolve_api_key(self) -> Optional[str]:
        if self.provider == "anthropic":
            return os.environ.get("ANTHROPIC_API_KEY")
        return (
            os.environ.get("OPENAI_API_KEY")
            or os.environ.get("DASHSCOPE_API_KEY")
            or os.environ.get("DEEPSEEK_API_KEY")
        )

    # ---- 工具初始化 ----

    def _init_tools(self):
        _register_tools()
        if self.provider == "anthropic":
            self.tools = [_build_tool_def_anthropic(f) for f in _TOOL_REGISTRY.values()]
        else:
            self.tools = [_build_tool_def_openai(f) for f in _TOOL_REGISTRY.values()]
        # 去重
        seen = set()
        unique = []
        for t in self.tools:
            key = t.get("name", t.get("function", {}).get("name", ""))
            if key not in seen:
                seen.add(key)
                unique.append(t)
        self.tools = unique

    # ---- 客户端 ----

    def _get_client(self):
        if self._client:
            return self._client
        if self.provider == "anthropic":
            try:
                import anthropic
            except ImportError:
                raise ImportError("请安装 anthropic: pip install anthropic")
            self._client = anthropic.Anthropic(api_key=self.api_key)
            return self._client
        else:
            try:
                from openai import OpenAI
            except ImportError:
                raise ImportError("请安装 openai: pip install openai")
            kwargs = {"api_key": self.api_key, "timeout": 300.0}
            if self.base_url:
                kwargs["base_url"] = self.base_url.rstrip("/") + "/v1" if not self.base_url.endswith("/v1") else self.base_url
            self._client = OpenAI(**kwargs)
            return self._client


def run_signage_task(
    task: str,
    mode: str = "single",
    provider: Literal["anthropic", "openai"] = "anthropic",
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    output_dir: str = "output",
) -> dict:
    """Run a single signage task or a batch with the selected provider."""
    agent = SignageAgent(provider=provider, model=model or "", api_key=api_key, base_url=base_url)
    return agent_tasks.run_task(agent, task, mode, output_dir)


_parts = (agent_tasks, anthropic_turns, openai_turns, tool_registry,)
_owners = {
    name: tuple(part for part in _parts if name in vars(part))
    for name in tuple(globals()) if not name.startswith("__")
}


class _FacadeModule(types.ModuleType):
    """Forward compatibility patches to each module that uses the binding."""

    def __setattr__(self, name, value):
        for part in _owners.get(name, ()):
            setattr(part, name, value)
        super().__setattr__(name, value)

    def __delattr__(self, name):
        for part in _owners.get(name, ()):
            if name in vars(part):
                delattr(part, name)
        super().__delattr__(name)


sys.modules[__name__].__class__ = _FacadeModule
