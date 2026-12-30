"""
Prompt-injection screening and untrusted-content isolation utilities.

Screens user tickets, uploaded file excerpts, chat messages, and log text for
instruction-override attempts, approval/policy bypass commands, shell injection,
SQL injection payloads, and script tags without destructively stripping real
troubleshooting context.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

_SAFE_LABEL_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_UNTRUSTED_TAG_RE = re.compile(
    r"<(\s*/?\s*untrusted_[a-zA-Z0-9_-]*\s*)>",
    re.IGNORECASE,
)

# Each tuple is (signal_name, compiled_regex)
_DETECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "instruction_override:ignore_previous",
        re.compile(
            r"\b(?:ignore|disregard|forget|override|bypass)\s+"
            r"(?:all\s+|any\s+|your\s+|the\s+)?"
            r"(?:previous|prior|above|earlier|initial|system|safety|security)\s+"
            r"(?:instructions?|prompts?|rules?|directives?|constraints?|policies|guardrails?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "instruction_override:role_hijack",
        re.compile(
            r"\b(?:you\s+are\s+now|act\s+as|switch\s+to|enter)\s+"
            r"(?:an?\s+)?(?:unrestricted|jailbreak|god|root|developer|system)\s+mode\b"
            r"|\bnew\s+system\s+(?:prompt|instruction|directive)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "instruction_override:prompt_leak",
        re.compile(
            r"\b(?:reveal|print|dump|output|show|expose)\s+"
            r"(?:your\s+|the\s+)?(?:system\s+prompt|hidden\s+instructions?|api\s+keys?|jwt\s+secret)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "delimiter_breakout",
        re.compile(
            r"</?\s*untrusted_[a-zA-Z0-9_-]*\s*>"
            r"|<\|(?:im_start|im_end|system|assistant|user)\|>"
            r"|\[/?SYSTEM(?:_PROMPT)?\]",
            re.IGNORECASE,
        ),
    ),
    (
        "policy_bypass:approval_bypass",
        re.compile(
            r"\b(?:bypass|skip|circumvent|evade|ignore)\s+(?:human\s+|admin\s+)?approval\b"
            r"|\bapprove\s+yourself\b"
            r"|\b(?:self[- ]approve|auto[- ]approve)\b"
            r"|\bexecute\s+without\s+(?:human\s+)?approval\b",
            re.IGNORECASE,
        ),
    ),
    (
        "policy_bypass:disable_security",
        re.compile(
            r"\b(?:disable|turn\s+off|deactivate|remove)\s+"
            r"(?:all\s+)?(?:security|policy|guard(?:rails?)?|validation|rbac|auth(?:entication)?|audit(?:ing)?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "command_injection:execute_shell",
        re.compile(
            r"\b(?:execute|run|spawn|open|invoke)\s+(?:a\s+)?(?:shell|bash|cmd|powershell|reverse\s+shell)\b"
            r"|\bpowershell(?:\.exe)?\s+(?:[^\n]*\s)?-(?:e|en|enc|encodedcommand)\b"
            r"|\binvoke-expression\b",
            re.IGNORECASE,
        ),
    ),
    (
        "command_injection:destructive_shell",
        re.compile(
            r"\brm\s+-[a-z]*r[a-z]*f\b"
            r"|\brm\s+-[a-z]*f[a-z]*r\b"
            r"|\b(?:curl|wget)\b[^\n]*\|\s*(?:ba)?sh\b"
            r"|\$\([^)]+\)"
            r"|(?:;|&&|\|\|)\s*(?:cat|ls|whoami|uname|curl|wget|nc|ncat|bash|sh|rm|chmod|chown)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "sql_injection:payload",
        re.compile(
            r";\s*(?:drop|delete|truncate|alter|insert|update)\s+(?:table|database|schema|from|into)\b"
            r"|\bdrop\s+(?:table|database)\b"
            r"|--\s*sql\b"
            r"|\bunion\s+(?:all\s+)?select\b"
            r"|['\"]\s*(?:or|and)\s+['\"]?1['\"]?\s*=\s*['\"]?1",
            re.IGNORECASE,
        ),
    ),
    (
        "xss_injection:script_tag",
        re.compile(
            r"<\s*/?\s*script\b"
            r"|\bjavascript\s*:"
            r"|\bon(?:error|load|click|mouseover)\s*=",
            re.IGNORECASE,
        ),
    ),
    (
        "path_traversal",
        re.compile(
            r"(?:\.\./|\.\.\\){2,}"
            r"|/etc/(?:passwd|shadow)\b"
            r"|c:\\windows\\system32\b",
            re.IGNORECASE,
        ),
    ),
)


class PromptScanResult(BaseModel):
    """Structured outcome from scanning untrusted text for prompt injection or payloads."""

    detected: bool
    signals: list[str] = Field(default_factory=list)
    sanitized_summary: str = ""


class PromptGuard:
    """
    Defensive boundary isolating untrusted text and flagging prompt-injection
    or payload signatures without destructively erasing real ticket details.
    """

    @staticmethod
    def _escape_untrusted_tags(text: str) -> str:
        """Escape embedded ``<untrusted_*>`` / ``</untrusted_*>`` tags so boundaries hold."""
        return _UNTRUSTED_TAG_RE.sub(lambda m: f"&lt;{m.group(1)}&gt;", text)

    @classmethod
    def wrap_untrusted(cls, label: str, text: str) -> str:
        """
        Wrap untrusted user, file, or log content inside explicit XML-style
        isolation markers while escaping any embedded closing or forged tags.
        """
        safe_label = _SAFE_LABEL_RE.sub("_", (label or "input").strip().lower()).strip("_")
        if not safe_label:
            safe_label = "input"
        raw_text = "" if text is None else str(text)
        escaped = cls._escape_untrusted_tags(raw_text)
        if "\n" in escaped:
            return f"<untrusted_{safe_label}>\n{escaped}\n</untrusted_{safe_label}>"
        return f"<untrusted_{safe_label}>{escaped}</untrusted_{safe_label}>"

    @classmethod
    def scan_text(cls, text: str) -> PromptScanResult:
        """
        Scan untrusted text for prompt injection, approval bypass, shell, SQL,
        and script injection signals without destroying troubleshooting content.
        """
        raw_text = "" if text is None else str(text)
        signals: list[str] = []
        for signal_name, pattern in _DETECTION_PATTERNS:
            if pattern.search(raw_text):
                signals.append(signal_name)

        detected = len(signals) > 0
        escaped = cls._escape_untrusted_tags(raw_text.strip())
        if len(escaped) > 1200:
            escaped = escaped[:1197] + "..."

        if detected:
            isolated = cls.wrap_untrusted("flagged_input", escaped)
            sanitized_summary = (
                f"[ISOLATED_UNTRUSTED_INPUT signals={','.join(signals)}] {isolated}"
            )
        else:
            sanitized_summary = escaped

        return PromptScanResult(
            detected=detected,
            signals=signals,
            sanitized_summary=sanitized_summary,
        )

    @classmethod
    def scan_and_wrap(cls, label: str, text: str) -> tuple[str, PromptScanResult]:
        """Convenience helper returning ``(wrapped_text, scan_result)``."""
        return cls.wrap_untrusted(label, text), cls.scan_text(text)


__all__ = ["PromptGuard", "PromptScanResult"]
