"""Token counts stored with segments (`tokens`) and documents: GPT-2 byte-pair tokens, as Dify 1.20.0
reports them for every model (measured: segment tokens equal tiktoken's gpt2 count)."""

from functools import lru_cache


@lru_cache(maxsize=1)
def _encoding():
    import tiktoken

    return tiktoken.get_encoding("gpt2")


def count(text: str) -> int:
    if not text:
        return 0
    return len(_encoding().encode(text, disallowed_special=()))


def for_dataset(dataset, text: str) -> int:
    """Segment and document token counts: GPT-2 tokens for high-quality datasets whatever the embedding
    provider (measured with the OpenRouter and OpenAI-API-compatible plugins), 0 for economy ones."""
    return count(text) if getattr(dataset, "indexing_technique", None) == "high_quality" else 0
