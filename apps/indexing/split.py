"""Chunking of cleaned document text into segments and child chunks [Hợp đồng: process_rule].

Observable behaviour reproduced (measured on Dify 1.20.0 with the parity flows k and l):
  * Recursive splitting: a text is cut on the first separator of a list that occurs in it; the
    separator stays at the end of the piece before it. Pieces shorter than the chunk size are packed
    together up to the chunk size, carrying an overlap of up to `overlap` from the previous chunk;
    a piece that is too long is cut again with the remaining separators. Chunks are stripped and
    empty ones dropped.
  * Automatic rules (and the recursive step of every mode) use the separators
    "\\n\\n", "。", ". ", " ", "" with lengths counted in characters.
  * A custom separator is a fixed cut: the text is split on it, the separator itself is removed,
    each part becomes a chunk on its own (parts are not packed together) and only a part longer
    than the chunk size is cut again recursively.
"""

from collections.abc import Callable, Sequence

RECURSIVE_SEPARATORS = ("\n\n", "。", ". ", " ", "")


def _pieces(text: str, separator: str) -> list[str]:
    if separator == "":
        return list(text)
    parts = text.split(separator)
    out = [part + separator for part in parts[:-1]]
    out.append(parts[-1])
    return [p for p in out if p != ""]


class Packer:
    def __init__(self, size: int, overlap: int, length: Callable[[str], int] = len):
        self.size, self.overlap, self.length = size, overlap, length

    def pack(self, pieces: Sequence[str]) -> list[str]:
        """Join consecutive pieces into chunks of at most `size`, keeping an overlap tail."""
        chunks: list[str] = []
        window: list[str] = []
        lengths: list[int] = []
        total = 0
        for piece in pieces:
            n = self.length(piece)
            if window and total + n > self.size:
                self._emit(chunks, window)
                while window and (total > self.overlap or total + n > self.size):
                    total -= lengths.pop(0)
                    window.pop(0)
            window.append(piece)
            lengths.append(n)
            total += n
        self._emit(chunks, window)
        return chunks

    @staticmethod
    def _emit(chunks: list[str], window: list[str]):
        text = "".join(window).strip()
        if text:
            chunks.append(text)

    def recursive(self, text: str, separators: Sequence[str] = RECURSIVE_SEPARATORS) -> list[str]:
        separator: str = separators[-1]
        rest: tuple[str, ...] = ()
        for index, candidate in enumerate(separators):
            if candidate == "" or candidate in text:
                separator, rest = candidate, tuple(separators[index + 1 :])
                break
        chunks: list[str] = []
        good: list[str] = []
        for piece in _pieces(text, separator):
            if self.length(piece) < self.size:
                good.append(piece)
                continue
            if good:
                chunks += self.pack(good)
                good = []
            if rest:
                chunks += self.recursive(piece, rest)
            else:
                stripped = piece.strip()
                if stripped:
                    chunks.append(stripped)
        if good:
            chunks += self.pack(good)
        return chunks


def automatic(text: str, size: int = 500, overlap: int = 50, length: Callable[[str], int] = len) -> list[str]:
    return Packer(size, overlap, length).recursive(text)


def fixed(text: str, separator: str, size: int, overlap: int, length: Callable[[str], int] = len, *, strip: bool = True) -> list[str]:
    """Cut on a fixed separator; parts within the size stay whole (stripped, or as they are with
    strip=False, the way parent chunks are kept), longer parts are cut again recursively."""
    packer = Packer(size, overlap, length)
    chunks: list[str] = []
    for part in text.split(separator) if separator else [text]:
        if packer.length(part) > size:
            chunks += packer.recursive(part)
        elif part.strip():
            chunks.append(part.strip() if strip else part)
    return chunks
