"""Document-level k-fold splits, stratified by the dataset's sampling strata.

Pages of one document never sit on both sides of a split. Documents are grouped by stratum (density, imagery),
shuffled within each group by the seed and dealt round-robin over the folds, carrying on from fold to fold between
groups, so every fold gets a share of each stratum and the folds differ in size by at most one document.
"""

from __future__ import annotations

import random
from collections.abc import Mapping
from typing import Any


def assign_folds(documents: Mapping[str, Mapping[str, Any]], k: int, seed: int = 0) -> dict[str, int]:
    """hash_id -> fold (0..k-1); ``documents`` as ``Dataset.documents()`` gives them."""
    if len(documents) < k:
        raise ValueError(f'{len(documents)} documents cannot fill {k} folds')
    groups: dict[tuple[str, ...], list[str]] = {}
    for hash_id, document in sorted(documents.items()):
        stratum = document.get('stratum') or {}
        groups.setdefault(tuple(str(stratum.get(key)) for key in ('density', 'imagery')), []).append(hash_id)
    rng = random.Random(seed)
    folds: dict[str, int] = {}
    for key in sorted(groups):
        members = groups[key]
        rng.shuffle(members)
        for hash_id in members:
            folds[hash_id] = len(folds) % k
    return folds
