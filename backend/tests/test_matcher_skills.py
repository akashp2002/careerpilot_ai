import torch

from app.core import matcher


class _OneHotModel:
    """Each distinct skill is its own direction: equal names match, others don't."""

    def __init__(self):
        self.vocab = {}

    def encode(self, texts, convert_to_tensor=True):
        vectors = []
        for text in texts:
            index = self.vocab.setdefault(text.lower(), len(self.vocab))
            vector = torch.zeros(64)
            vector[index] = 1.0
            vectors.append(vector)
        return torch.stack(vectors)


def test_an_alternative_counts_as_matched(monkeypatch):
    model = _OneHotModel()
    monkeypatch.setattr(matcher, "get_model", lambda: model)
    candidate = ["Flask", "SQL"]
    embeddings = model.encode(candidate)

    ratio, matched, missing = matcher.compute_skill_overlap(
        candidate, ["Django or Flask", "Kafka", "SQL"], 1000, embeddings)

    assert matched == ["Django or Flask", "SQL"] and missing == ["Kafka"]
    assert round(ratio, 2) == 0.67
