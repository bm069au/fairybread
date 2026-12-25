"""Measure actual prompt token counts without character-based estimates."""

import hashlib

def measure_prompt_savings(
    before,
    after,
    *,
    encode,
    tokenizer_name,
):
    """Compare two complete rendered prompts with the same tokenizer."""
    if type(before) is not str or type(after) is not str:
        raise TypeError("Complete rendered prompt strings are required.")
    if not callable(encode):
        raise TypeError("A model tokenizer is required.")
    if type(tokenizer_name) is not str or not tokenizer_name.strip():
        raise ValueError("Tokenizer identity is required.")

    before_count = len(encode(before))
    after_count = len(encode(after))
    saved = before_count - after_count

    return {
        "tokenizer": tokenizer_name,
        "before_tokens": before_count,
        "after_tokens": after_count,
        "saved_tokens": saved,
        "saved_percent": (
            round(100.0 * saved / before_count, 4)
            if before_count else None
        ),
        "before_sha256": hashlib.sha256(
            before.encode("utf-8")
        ).hexdigest(),
        "after_sha256": hashlib.sha256(
            after.encode("utf-8")
        ).hexdigest(),
    }