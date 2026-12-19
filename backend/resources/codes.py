import re

CODE_RE = re.compile(r"^(?:FC2-PPV-[0-9]{5,9}|[A-Z0-9]{2,12}-[0-9]{2,7}[A-Z]?)$", re.IGNORECASE)


def normalize_code(value: str) -> str:
    code = value.strip().upper().replace("_", "-")
    if not CODE_RE.fullmatch(code):
        raise ValueError("番号格式无效；示例：MIDV-258")
    return code
