"""Blocking and streaming Claude tool turns."""

import json

from .tool_registry import _execute_with_preview, logger


class AnthropicTurns:
    def _run_anthropic(self, task: str, system: str, max_turns: int) -> dict:
        client = self._get_client()
        messages: list[dict] = [{"role": "user", "content": task}]
        turn, total_calls, errors = 0, 0, []

        while turn < max_turns:
            turn += 1
            logger.info(f"Agent 第 {turn} 轮请求…")

            try:
                response = client.messages.create(
                    model=self.model, max_tokens=4096,
                    system=system, tools=self.tools, messages=messages,
                )
            except Exception as e:
                logger.error(f"Claude API 调用失败: {e}")
                errors.append(f"API 错误: {e}")
                break

            stop = response.stop_reason

            if stop == "end_turn":
                text = "".join(b.text for b in response.content if b.type == "text")
                return {"success": True, "message": text, "turns": turn, "tool_calls": total_calls, "errors": errors}

            elif stop == "tool_use":
                tool_results = []
                assistant_blocks = []

                for block in response.content:
                    if block.type == "text":
                        assistant_blocks.append({"type": "text", "text": block.text})
                    elif block.type == "tool_use":
                        total_calls += 1
                        tool_name = block.name
                        tool_input = block.input if isinstance(block.input, dict) else {}
                        logger.info(f"  调用工具: {tool_name}({tool_input})")
                        result, _, image_b64 = _execute_with_preview(tool_name, tool_input)

                        assistant_blocks.append({
                            "type": "tool_use", "id": block.id,
                            "name": block.name, "input": block.input,
                        })

                        tr_block = {
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": json.dumps(result, ensure_ascii=False, default=str),
                        }
                        if image_b64:
                            tr_block["content"] = [
                                {"type": "text", "text": json.dumps(result, ensure_ascii=False, default=str)},
                                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": image_b64}},
                            ]
                        tool_results.append(tr_block)

                messages.append({"role": "assistant", "content": assistant_blocks})
                messages.append({"role": "user", "content": tool_results})
            else:
                errors.append(f"意外的 stop_reason: {stop}")
                break

        return {"success": False, "message": f"达到最大轮次 {max_turns}", "turns": turn, "tool_calls": total_calls, "errors": errors}

    def _run_anthropic_stream(self, task: str, system: str, max_turns: int):
        """Anthropic 调用循环 — 生成器版本，逐事件 yield"""
        client = self._get_client()
        messages: list[dict] = [{"role": "user", "content": task}]
        turn, total_calls, errors = 0, 0, []

        hit_max = False
        while turn < max_turns:
            turn += 1
            yield {"type": "thinking", "turn": turn}

            try:
                response = client.messages.create(
                    model=self.model, max_tokens=4096,
                    system=system, tools=self.tools, messages=messages,
                )
            except Exception as e:
                yield {"type": "error", "error": f"API 错误 (第{turn}轮): {e}"}
                errors.append(f"API 错误: {e}")
                break

            stop = response.stop_reason

            if stop == "end_turn":
                text = "".join(b.text for b in response.content if b.type == "text")
                yield {"type": "text", "content": text}
                yield {"type": "final", "success": True, "message": text, "turns": turn, "tool_calls": total_calls, "errors": errors}
                return

            elif stop == "tool_use":
                tool_results = []
                assistant_blocks = []

                for block in response.content:
                    if block.type == "text":
                        assistant_blocks.append({"type": "text", "text": block.text})
                        yield {"type": "text", "content": block.text}
                    elif block.type == "tool_use":
                        total_calls += 1
                        tool_name = block.name
                        tool_input = block.input if isinstance(block.input, dict) else {}
                        yield {"type": "tool_call", "name": tool_name, "input": tool_input}

                        result, png_path, image_b64 = _execute_with_preview(tool_name, tool_input)
                        yield {"type": "tool_result", "name": tool_name, "result": result}

                        assistant_blocks.append({
                            "type": "tool_use", "id": block.id,
                            "name": block.name, "input": block.input,
                        })

                        if image_b64:
                            yield {"type": "preview", "path": png_path, "base64": image_b64}

                        tr_block = {
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": json.dumps(result, ensure_ascii=False, default=str),
                        }
                        if image_b64:
                            tr_block["content"] = [
                                {"type": "text", "text": json.dumps(result, ensure_ascii=False, default=str)},
                                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": image_b64}},
                            ]
                        tool_results.append(tr_block)

                messages.append({"role": "assistant", "content": assistant_blocks})
                messages.append({"role": "user", "content": tool_results})
            else:
                yield {"type": "error", "error": f"意外的 stop_reason: {stop}"}
                errors.append(f"意外的 stop_reason: {stop}")
                break
        else:
            hit_max = True

        final_msg = f"达到最大轮次 {max_turns}" if hit_max else f"任务因错误终止（共 {turn} 轮）"
        yield {"type": "final", "success": False, "message": final_msg, "turns": turn, "tool_calls": total_calls, "errors": errors}
