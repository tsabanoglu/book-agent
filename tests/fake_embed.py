"""A deterministic stand-in for bge-m3 used in tests.

Each 'topic' is one axis; a text gets weight on an axis for every
(multilingual) topic word it contains. This mimics what we rely on from the
real model: texts about the same theme point the same way, whatever the language.
"""
TOPICS = [
    ["lonely", "loneliness", "alone", "einsamkeit", "einsam", "yalnız", "yalnızlık"],
    ["city", "großstadt", "stadt", "şehir", "metropolis"],
    ["empire", "imperium", "imparatorluk"],
    ["bread", "food", "brot", "ekmek"],
]


def fake_vector(text: str) -> list[float]:
    low = text.lower()
    vec = [float(sum(low.count(w) for w in words)) for words in TOPICS]
    vec.append(0.1)  # small shared component so no vector is all zeros
    return vec


def fake_embed(texts, model="bge-m3"):
    return [fake_vector(t) for t in texts]
