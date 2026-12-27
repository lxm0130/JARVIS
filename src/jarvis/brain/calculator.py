"""Bounded phone arithmetic. No eval, screenshots, CLI or per-key taps."""

import asyncio
import operator
import re
from decimal import Decimal, Inexact, localcontext

PACKAGE = "com.google.android.calculator"
ACTIVITY = "com.android.calculator2.Calculator"
NUMBER = r"[0-9]{1,12}(?:\.[0-9]{1,8})?"
COMMAND = re.compile(
    r"(?:请\s*)?(?:帮我\s*)?(?:(?:打开|使用|用)\s*(?:谷歌|Google)?\s*计算器"
    r"\s*[,，]?\s*(?:帮我)?(?:计算|算算|算)?|计算|算算)"
    rf"\s*(?:一下)?\s*[:：]?\s*({NUMBER})\s*(乘以|除以|[xX×*÷/＋+－−乘加减-])"
    rf"\s*({NUMBER})\s*(?:等于多少|是多少|=)?[？?。]?"
)
OPS = {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv}


def calculate(text):
    match = COMMAND.fullmatch(text.strip())
    if not match:
        return None
    a, sign, b = match.groups()
    op = next(
        k
        for k, group in (("+", "+＋加"), ("-", "-－−减"), ("*", "xX×*乘"), ("/", "÷/除"))
        if sign[0] in group
    )
    display = a + {"*": " × ", "/": " ÷ "}.get(op, f" {op} ") + b
    if op == "/" and not Decimal(b):
        return "除数不能为零。", None
    with localcontext() as ctx:
        ctx.prec = 48
        value = OPS[op](Decimal(a), Decimal(b))
        rounded = ctx.flags[Inexact]
        result = format(value, ".16g") if rounded else format(value.normalize(), "f")
    return display + (" ≈ " if rounded else " = ") + result, (
        a + op + b + "=" if "计算器" in text else None
    )


async def dispatch(text, calculation, service, hub):
    answer, expression = calculation
    await hub.post_assistant_reply(answer, kind="reply")
    if not expression:
        return
    steps = service.phone_steps
    if steps.busy.locked():
        await hub.post_assistant_reply("手机正在执行其他操作，未输入算式。", kind="alert")
        return
    async with steps.busy:
        await hub.set_running_goal(text)
        generation = hub.goal_generation

        def active():
            return hub.goal_generation == generation and not hub.abort_requested

        async def ready():
            fg = await service.driver.get_foreground()
            return (fg.package, fg.activity) == (PACKAGE, ACTIVITY)

        try:
            if not await ready():
                if not active() or steps.begin():
                    return
                opened = await service.start_activity(PACKAGE, intent_summary="打开计算器")
                if not opened.get("ok"):
                    await hub.post_assistant_reply("未能打开 Google 计算器。", kind="alert")
                    return
                for _ in range(15):
                    if not active() or await ready():
                        break
                    await asyncio.sleep(0.1)
            if not active():
                return
            if not await ready() or steps.begin():
                await hub.post_assistant_reply(
                    "未确认计算器页面或已到步数上限，未输入。", kind="alert"
                )
                return
            if not active():
                return
            result = await service.input_text(
                expression,
                intent_summary="计算器整式输入",
                _phone_package="",
                _expected_target=(PACKAGE, ACTIVITY),
            )
            if not result.get("ok"):
                await hub.post_assistant_reply(
                    "计算器输入未获确认或失败，已停止，不会重试。", kind="alert"
                )
        finally:
            if hub.goal_generation == generation:
                await hub.set_running_goal(None)
