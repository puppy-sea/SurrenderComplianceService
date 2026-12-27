"""PromptMasker — LLM Gateway 脱敏层，基于正则表达式."""

import re

from llm.models import SensitivityLevel


class PromptMasker:
    """按敏感级别对提示词文本进行脱敏处理。

    - NONE:  原样返回
    - MASKED: 掩码身份证号（15-18 位）和手机号（11 位）
    - SENSITIVE: MASKED 的全部规则 + 金额替换（→ [amount_N]）
    """

    # 15-18 位身份证号：保留前 4 + 后 4，中间用 **** 代替
    _ID_PATTERN = re.compile(
        r'(?<!\d)(\d{4})\d{7,10}(\d{4})(?!\d)'
    )

    # 11 位手机号（1 开头）：保留前 3 + 后 4，中间用 **** 代替
    _PHONE_PATTERN = re.compile(
        r'(?<!\d)(1\d{2})\d{4}(\d{4})(?!\d)'
    )

    # 金额：数字（可带小数）+ 可选空格 + "元"
    _AMOUNT_PATTERN = re.compile(
        r'(\d+\.?\d*)(\s*元)'
    )

    def apply(self, prompt: str, level: SensitivityLevel) -> str:
        """对 *prompt* 按 *level* 级别脱敏，返回脱敏后的文本。"""
        if level == SensitivityLevel.NONE:
            return prompt

        result = prompt

        if level in (SensitivityLevel.MASKED, SensitivityLevel.SENSITIVE):
            result = self._ID_PATTERN.sub(r'\1****\2', result)
            result = self._PHONE_PATTERN.sub(r'\1****\2', result)

        if level == SensitivityLevel.SENSITIVE:
            counter = 0

            def _replace_amount(m: re.Match) -> str:
                nonlocal counter
                counter += 1
                return f'[amount_{counter}]{m.group(2)}'

            result = self._AMOUNT_PATTERN.sub(_replace_amount, result)

        return result