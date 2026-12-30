"""PromptMasker 脱敏层 — TDD tests"""
import pytest
from llm.masker import PromptMasker
from llm.models import SensitivityLevel


# ─── RED 1: NONE 级别原样返回 ───

def test_masker_none_returns_unchanged():
    """NONE 级别不对文本做任何修改"""
    masker = PromptMasker()
    text = "张三的身份证号是110101199001011234，手机号是13800138000"
    result = masker.apply(text, SensitivityLevel.NONE)
    assert result == text


# ─── RED 2: MASKED 级别掩码 18 位身份证号 ───

def test_masker_masked_masks_18_digit_id():
    """MASKED 级别将 18 位身份证号中间部分替换为星号"""
    masker = PromptMasker()
    text = "身份证号：110101199001011234"
    result = masker.apply(text, SensitivityLevel.MASKED)
    assert "110101199001011234" not in result
    assert "1101****1234" in result


# ─── RED 3: MASKED 级别掩码 11 位手机号 ───

def test_masker_masked_masks_phone():
    """MASKED 级别将 11 位手机号中间 4 位替换为星号"""
    masker = PromptMasker()
    text = "联系电话：13800138000"
    result = masker.apply(text, SensitivityLevel.MASKED)
    assert "13800138000" not in result
    assert "138****8000" in result


# ─── RED 4: SENSITIVE 级别替换单个金额 ───

def test_masker_sensitive_replaces_single_amount():
    """SENSITIVE 级别将 '12350 元' 中的金额替换为 [amount_1]"""
    masker = PromptMasker()
    text = "转账金额 12350 元已到账"
    result = masker.apply(text, SensitivityLevel.SENSITIVE)
    assert "12350" not in result
    assert "[amount_1] 元" in result


# ─── RED 5: SENSITIVE 级别替换多个金额、序号递增 ───

def test_masker_sensitive_replaces_multiple_amounts():
    """SENSITIVE 级别对多个金额依次替换，序号递增"""
    masker = PromptMasker()
    text = "账户余额 1000 元，消费 250.5 元，剩余 749.5 元"
    result = masker.apply(text, SensitivityLevel.SENSITIVE)
    assert "[amount_1] 元" in result
    assert "[amount_2] 元" in result
    assert "[amount_3] 元" in result
    assert "1000" not in result
    assert "250.5" not in result
    assert "749.5" not in result


# ─── RED 6: 空字符串不报错 ───

def test_masker_empty_string_does_not_error():
    """空字符串输入不应抛出异常"""
    masker = PromptMasker()
    result = masker.apply("", SensitivityLevel.MASKED)
    assert result == ""
    result = masker.apply("", SensitivityLevel.SENSITIVE)
    assert result == ""


# ─── RED 7: 无敏感内容的文本原样返回 ───

def test_masker_no_sensitive_content_returns_unchanged():
    """不含任何敏感信息的文本应原样返回"""
    masker = PromptMasker()
    text = "这是一段普通的文本，没有证件号也没有手机号。"
    result_masked = masker.apply(text, SensitivityLevel.MASKED)
    assert result_masked == text
    result_sensitive = masker.apply(text, SensitivityLevel.SENSITIVE)
    assert result_sensitive == text