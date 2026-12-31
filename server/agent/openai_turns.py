"""Blocking and streaming OpenAI-compatible tool turns."""

import json
import os

from .tool_registry import _execute_with_preview, logger


class OpenAITurns:
    def _run_openai(self, task: str, system: str, max_turns: int) -> dict:
        client = self._get_client()
        messages: list[dict] = [
            {"role": "system", "content": system},
            {"role": "user", "content": task},
        ]
        turn, total_calls, errors = 0, 0, []

        while turn < max_turns:
            turn += 1
            logger.info(f"Agent 第 {turn} 轮请求…")

            try:
                response = client.chat.completions.create(
                    model=self.model,
                    max_tokens=4096,
                    messages=messages,
                    tools=self.tools,
                    tool_choice="auto",
                )
            except Exception as e:
                logger.error(f"API 调用失败: {e}")
                errors.append(f"API 错误: {e}")
                break

            choice = response.choices[0]
            msg = choice.message

            # 有 tool_calls → 执行工具
            if msg.tool_calls:
                total_calls += len(msg.tool_calls)

                # 追加 assistant 消息（含 tool_calls）
                messages.append({
                    "role": "assistant",
                    "content": msg.content or "",
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                        }
                        for tc in msg.tool_calls
                    ],
                })

                preview_images = []

                for tc in msg.tool_calls:
                    tool_name = tc.function.name
                    try:
                        tool_input = json.loads(tc.function.arguments)
                    except json.JSONDecodeError:
                        tool_input = {}
                    logger.info(f"  调用工具: {tool_name}({tool_input})")
                    result, png_path, image_b64 = _execute_with_preview(tool_name, tool_input)

                    # OpenAI 每个 tool 结果是一条独立 role=tool 消息
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps(result, ensure_ascii=False, default=str),
                    })

                    # 收集预览图
                    if image_b64:
                        preview_images.append((png_path, image_b64))

                # 视觉反馈：预览图导出后，追加 user 消息让模型看图
                for img_path, image_b64 in preview_images:
                    if image_b64:
                        messages.append({
                            "role": "user",
                            "content": [
                                {"type": "text", "text": f"这是刚才导出的预览图 {os.path.basename(img_path)}，请仔细检查设计是否符合要求。"},
                                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_b64}"}},
                            ],
                        })
                        logger.info("  预览图已发送给模型进行视觉检查")

            # finish_reason == "stop" → 对话结束
            elif choice.finish_reason == "stop":
                return {
                    "success": True,
                    "message": msg.content or "",
                    "turns": turn,
                    "tool_calls": total_calls,
                    "errors": errors,
                }
            else:
                errors.append(f"意外的 finish_reason: {choice.finish_reason}")
                break

        return {"success": False, "message": f"达到最大轮次 {max_turns}", "turns": turn, "tool_calls": total_calls, "errors": errors}

    def _run_openai_stream(self, task: str, system: str, max_turns: int):
        """OpenAI 兼容调用循环 — 生成器版本，逐事件 yield"""
        client = self._get_client()
        messages: list[dict] = [
            {"role": "system", "content": system},
            {"role": "user", "content": task},
        ]
        turn, total_calls, errors = 0, 0, []

        hit_max = False
        while turn < max_turns:
            turn += 1
            yield {"type": "thinking", "turn": turn}

            try:
                response = client.chat.completions.create(
                    model=self.model, max_tokens=4096,
                    messages=messages, tools=self.tools, tool_choice="auto",
                )
            except Exception as e:
                yield {"type": "error", "error": f"API 错误 (第{turn}轮): {e}"}
                errors.append(f"API 错误: {e}")
                break

            choice = response.choices[0]
            msg = choice.message

            reasoning = getattr(msg, "reasoning_content", None)
            if reasoning:
                yield {"type": "reasoning", "content": reasoning}

            if msg.tool_calls:
                total_calls += len(msg.tool_calls)

                messages.append({
                    "role": "assistant", "content": msg.content or "",
                    "tool_calls": [{"id": tc.id, "type": "function",
                                    "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                                   for tc in msg.tool_calls],
                })

                preview_images = []

                for tc in msg.tool_calls:
                    tool_name = tc.function.name
                    try:
                        tool_input = json.loads(tc.function.arguments)
                    except json.JSONDecodeError:
                        tool_input = {}
                    yield {"type": "tool_call", "name": tool_name, "input": tool_input}

                    result, png_path, image_b64 = _execute_with_preview(tool_name, tool_input)
                    yield {"type": "tool_result", "name": tool_name, "result": result}

                    messages.append({"role": "tool", "tool_call_id": tc.id,
                                     "content": json.dumps(result, ensure_ascii=False, default=str)})

                    if image_b64:
                        preview_images.append((png_path, image_b64))

                for img_path, image_b64 in preview_images:
                    if image_b64:
                        yield {"type": "preview", "path": img_path, "base64": image_b64}
                        messages.append({
                            "role": "user", "content": [
                                {"type": "text", "text": f"这是刚才导出的预览图 {os.path.basename(img_path)}，请仔细检查设计是否符合要求。"},
                                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_b64}"}},
                            ],
                        })

            elif choice.finish_reason == "stop":
                text = msg.content or ""
                yield {"type": "text", "content": text}
                yield {"type": "final", "success": True, "message": text, "turns": turn, "tool_calls": total_calls, "errors": errors}
                return
            else:
                yield {"type": "error", "error": f"意外的 finish_reason: {choice.finish_reason}"}
                errors.append(f"意外的 finish_reason: {choice.finish_reason}")
                break
        else:
            hit_max = True

        final_msg = f"达到最大轮次 {max_turns}" if hit_max else f"任务因错误终止（共 {turn} 轮）"
        yield {"type": "final", "success": False, "message": final_msg, "turns": turn, "tool_calls": total_calls, "errors": errors}
