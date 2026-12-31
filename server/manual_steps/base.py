"""Manual check result collection and connection setup."""

from core.connection import close_connection, get_connection, init_connection
from core.models import ToolResult


class TestResult:
    def __init__(self):
        self.passed = 0
        self.failed = 0
        self.skipped = 0
        self.details = []

    def step(self, name: str, result: ToolResult):
        if result.success:
            self.passed += 1
            self.details.append(f"  ✅ {name}: {result.message}")
        else:
            self.failed += 1
            self.details.append(f"  ❌ {name}: {result.error}")

    def skip(self, name: str, reason: str):
        self.skipped += 1
        self.details.append(f"  ⏭️  {name}: {reason}")

    def summary(self) -> str:
        total = self.passed + self.failed + self.skipped
        lines = [
            f"\n{'='*60}",
            f"测试结果: {self.passed} 通过 / {self.failed} 失败 / {self.skipped} 跳过 (共 {total})",
            f"{'='*60}",
        ]
        lines.extend(self.details)
        return "\n".join(lines)


def test_step1_connection(tr: TestResult):
    """步骤1：连接 CorelDRAW"""
    print("\n[步骤1] 连接 CorelDRAW…")
    ok = init_connection()
    if ok:
        conn = get_connection()
        tr.step("连接 CorelDRAW", ToolResult.ok(f"版本: {conn.status.version}"))
        return True
    else:
        conn = get_connection()
        app_name = getattr(conn.config, "app_name", "CorelDRAW.Application")
        detail = conn.status.last_error or "未知错误"
        tr.step("连接 CorelDRAW", ToolResult.fail(f"连接失败: {app_name}: {detail}"))
        return False
