"""forbidden_words — AC automaton-based forbidden word filter.

Detects forbidden words and their homophone/full-width variants in text.
Returns (word, position) tuples for each match.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field


@dataclass
class _TrieNode:
    children: dict[str, _TrieNode] = field(default_factory=dict)
    fail: _TrieNode | None = None
    output: list[str] = field(default_factory=list)


class ForbiddenWordFilter:
    """Aho-Corasick automaton for multi-pattern forbidden word matching.

    Built once at construction from a list of forbidden words.
    Supports homophone/full-width variant matching via an optional
    ``homophones`` map passed to ``scan()``.

    Usage::

        fw = ForbiddenWordFilter(["退保", "投诉", "全额退"])
        hits = fw.scan("您可以全额退保，有问题可投诉")
        # hits: [("全额退", 3), ("退保", 5), ("投诉", 11)]
    """

    def __init__(self, forbidden_words: list[str]):
        self.root = _TrieNode()
        self._patterns = list(forbidden_words)
        if forbidden_words:
            self._build_trie()
            self._build_fail_links()

    # ── build ──

    def _build_trie(self) -> None:
        for word in self._patterns:
            node = self.root
            for ch in word:
                if ch not in node.children:
                    node.children[ch] = _TrieNode()
                node = node.children[ch]
            node.output.append(word)

    def _build_fail_links(self) -> None:
        queue: deque[_TrieNode] = deque()
        for ch, child in self.root.children.items():
            child.fail = self.root
            queue.append(child)

        while queue:
            current = queue.popleft()
            for ch, child in current.children.items():
                queue.append(child)
                f_node = current.fail
                while f_node is not None and ch not in f_node.children:
                    f_node = f_node.fail
                child.fail = f_node.children[ch] if f_node is not None else self.root
                child.output.extend(child.fail.output)

    # ── scan ──

    def scan(self, text: str,
             homophones: dict[str, list[str]] | None = None) -> list[tuple[str, int]]:
        """Scan text for forbidden words and their variants.

        Args:
            text: Text to scan.
            homophones: Optional map of word → list of homophone/full-width variants.
                        Variants are matched by direct substring search (not AC trie).

        Returns:
            List of ``(matched_word, position)`` sorted by position ascending.
        """
        hits: list[tuple[str, int]] = []

        # AC automaton scan
        if self._patterns:
            node = self.root
            for i, ch in enumerate(text):
                while node is not self.root and ch not in node.children:
                    node = node.fail
                if ch in node.children:
                    node = node.children[ch]
                for word in node.output:
                    pos = i - len(word) + 1
                    hits.append((word, pos))

        # Homophone variant scan: direct substring search
        if homophones:
            for base_word, variants in homophones.items():
                for variant in variants:
                    pos = 0
                    while True:
                        pos = text.find(variant, pos)
                        if pos == -1:
                            break
                        hits.append((base_word, pos))
                        pos += 1

        hits.sort(key=lambda x: x[1])
        return hits