"""Single requests, batch workflows and visual checks."""

import os
from typing import Optional

from .prompts import get_system_prompt
from .tool_registry import _read_image_base64


class AgentTasks:
    def run_single(self, task: str, system_prompt: Optional[str] = None, max_turns: int = 30) -> dict:
        """执行单条任务的 Agent 循环"""
        system = system_prompt or get_system_prompt("full")
        if self.provider == "anthropic":
            return self._run_anthropic(task, system, max_turns)
        return self._run_openai(task, system, max_turns)

    def run_single_stream(self, task: str, system_prompt: Optional[str] = None, max_turns: int = 30):
        """执行单条任务的 Agent 循环 — 生成器版本，逐事件 yield 供 GUI 消费

        Yields events: thinking, text, tool_call, tool_result, preview, final, error
        """
        system = system_prompt or get_system_prompt("full")
        if self.provider == "anthropic":
            yield from self._run_anthropic_stream(task, system, max_turns)
        else:
            yield from self._run_openai_stream(task, system, max_turns)

    def run_batch(
        self, task: str, output_dir: str = "output",
        system_prompt: Optional[str] = None, max_turns_per_record: int = 20,
    ) -> dict:
        """执行批量任务的 Agent 循环"""
        os.makedirs(output_dir, exist_ok=True)
        batch_task = f"""{task}

请按流程处理每个文件：
1. 打开模板
2. 替换所有占位符文字
3. 视觉检查（导出预览图观察）
4. 印前处理（转曲、CMYK检查）
5. 导出 print/ 和 laser/ 子目录下的文件
6. 每条记录完成后汇报进度

输出目录: {output_dir}"""
        return self.run_single(batch_task, system_prompt=system_prompt, max_turns=max_turns_per_record * 50)

    def check_visual(self, image_path: str, context: str = "") -> dict:
        """对生成的预览图进行视觉检查"""
        image_base64 = _read_image_base64(image_path)
        if not image_base64:
            return {"success": False, "error": f"无法读取图片: {image_path}"}

        system = get_system_prompt("visual")
        user_msg = f"请检查这张门牌预览图。{context}" if context else "请检查这张设计预览图。"

        try:
            if self.provider == "anthropic":
                client = self._get_client()
                response = client.messages.create(
                    model=self.model, max_tokens=1024, system=system,
                    messages=[{
                        "role": "user",
                        "content": [
                            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": image_base64}},
                            {"type": "text", "text": user_msg},
                        ],
                    }],
                )
                text = "".join(b.text for b in response.content if b.type == "text")
                return {"success": True, "result": text}
            else:
                client = self._get_client()
                resp = client.chat.completions.create(
                    model=self.model, max_tokens=1024,
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": [
                            {"type": "text", "text": user_msg},
                            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_base64}"}},
                        ]},
                    ],
                )
                return {"success": True, "result": resp.choices[0].message.content or ""}
        except Exception as e:
            return {"success": False, "error": str(e)}


def run_task(agent, task, mode, output_dir):
    if mode == "batch":
        return agent.run_batch(task, output_dir=output_dir)
    return agent.run_single(task)
