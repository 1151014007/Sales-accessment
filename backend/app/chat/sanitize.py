"""联网搜索查询的确定性脱敏：模型提示词只辅助，出站校验以此为准。

覆盖手机号/座机、邮箱、身份证、订单号/客户编号、联系人标注（电话/微信/QQ/地址等）
与连续长数字串。缺少安全查询时绝不回退整段原文（返回 ok=False，调用方不得外发）。
"""
import re

_PII_PATTERNS = [
    # 手机号（含 +86 前缀）与带分隔的座机
    re.compile(r"(?:\+?86[- ]?)?1[3-9]\d{9}"),
    re.compile(r"(?:\+?\d{1,3}[- ]?)?(?:\d{3,4}[- ]?)?\d{7,8}(?:[- ]\d{1,6})?"),
    # 邮箱
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    # 身份证
    re.compile(r"\d{17}[\dXx]"),
    # 订单号/客户编号/运单号等标识
    re.compile(r"(?:订单号?|单号|订单编号|客户编号|会员号?|运单号?|order\s*id|order\s*no|customer\s*id)"
               r"[:：]?\s*[A-Za-z0-9_-]{4,}", re.IGNORECASE),
    # 联系人标注及其后内容：带冒号直接移除值；无冒号仅当值为字母/数字/@ 形态时移除
    re.compile(r"(?:电话|手机|微信|微信号|QQ|邮箱|联系人|收货地址|地址|姓名)"
               r"[:：]\s*[^\s，,。；;！!？?]{1,40}"),
    re.compile(r"(?:电话|手机|微信|微信号|QQ|邮箱|联系人|收货地址|姓名)"
               r"\s+[A-Za-z0-9@._-]{2,40}"),
    # 连续长数字串（>=6 位，兜底）
    re.compile(r"\d{6,}"),
    # 混合字母数字的长标识（>=10 位，如 SN/UUID 片段）
    re.compile(r"\b[A-Za-z0-9]{10,}\b"),
]

_STOPWORD_NOISE = re.compile(r"[0-9０-９]{1,}")


def strip_pii(text: str) -> str:
    cleaned = text or ""
    for pattern in _PII_PATTERNS:
        cleaned = pattern.sub(" ", cleaned)
    cleaned = _STOPWORD_NOISE.sub(" ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip(" ,，。;；:：")


def build_search_query(user_query: str, model_hint: str = "",
                       max_len: int = 60) -> tuple[str, bool]:
    """返回 (可外发的脱敏查询, 是否允许外发)。

    优先使用模型给出的 search_query（仍须过脱敏且长度足够）；不足时退回
    “脱敏后的用户问题”（仍是脱敏产物，不是原文回退）；两者都不安全时
    ok=False，调用方禁止外发。
    """
    for candidate in (model_hint, user_query):
        cleaned = strip_pii(candidate or "")
        if len(cleaned) >= 4:
            return cleaned[:max_len], True
    return "", False
