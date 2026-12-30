from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest
from docling_core.types.doc import BoundingBox, ContentLayer, DocItemLabel, DoclingDocument, ProvenanceItem, Size

from training.checkpoints import fold_model, resolve
from training.config import TrainConfig
from training.folds import assign_folds
from training.tasks.layout import page_boxes


def _documents() -> dict[str, dict]:
    strata = [('light', 'text'), ('dense', 'image_heavy'), ('typical', 'illustrated')]
    return {
        f'{i:03d}': {'stratum': {'density': strata[i % 3][0], 'imagery': strata[i % 3][1], 'length': 'short'}}
        for i in range(23)
    }


def test_folds_are_deterministic_disjoint_balanced_and_stratified() -> None:
    documents = _documents()
    folds = assign_folds(documents, k=5, seed=1)

    assert folds == assign_folds(documents, k=5, seed=1)
    assert folds != assign_folds(documents, k=5, seed=2)
    assert set(folds) == set(documents) and set(folds.values()) == set(range(5))
    sizes = Counter(folds.values()).values()
    assert max(sizes) - min(sizes) <= 1
    for stratum in {tuple(d['stratum'].values())[:2] for d in documents.values()}:
        members = [h for h, d in documents.items() if tuple(d['stratum'].values())[:2] == stratum]
        counts = Counter(folds[h] for h in members)
        assert max(counts.values()) - min(counts.get(k, 0) for k in range(5)) <= 1


def test_folds_need_a_document_per_fold() -> None:
    with pytest.raises(ValueError, match='cannot fill'):
        assign_folds(dict(list(_documents().items())[:3]), k=5)


def test_page_boxes_flip_to_top_left_keep_furniture_and_leave_out_text_inside_pictures() -> None:
    document = DoclingDocument(name='doc')
    document.add_page(page_no=1, size=Size(width=600, height=800))
    document.add_page(page_no=2, size=Size(width=600, height=800))

    def prov(l, t, r, b, page=1):
        return ProvenanceItem(page_no=page, bbox=BoundingBox.from_tuple((l, t, r, b), 'BOTTOMLEFT'), charspan=(0, 0))

    document.add_text(DocItemLabel.TEXT, 'body', prov=prov(10, 790, 110, 770))
    document.add_text(
        DocItemLabel.PAGE_HEADER, 'header', prov=prov(10, 799, 50, 795), content_layer=ContentLayer.FURNITURE
    )
    picture = document.add_picture(prov=prov(100, 500, 400, 200))
    document.add_text(DocItemLabel.TEXT, 'axis label', prov=prov(120, 220, 160, 210), parent=picture)

    pages = page_boxes(document)

    width, height, boxes = pages[1]
    assert (width, height) == (600, 800)
    assert sorted(boxes) == sorted(
        [
            (DocItemLabel.TEXT, 10, 10, 110, 30),
            (DocItemLabel.PAGE_HEADER, 10, 1, 50, 5),
            (DocItemLabel.PICTURE, 100, 300, 400, 600),
        ]
    )
    assert pages[2] == (600, 800, [])  # an annotated page with nothing on it is still a sample


def test_resolve_takes_repo_ids_model_folders_and_fold_folders(tmp_path: Path) -> None:
    trial = tmp_path / 'trial'
    (trial / 'fold_0' / 'best').mkdir(parents=True)
    (trial / 'fold_0' / 'best' / 'config.json').write_text('{}')
    (trial / 'folds.json').write_text('{"aaa": 0}')

    assert resolve('docling-project/docling-layout-heron') == 'docling-project/docling-layout-heron'
    assert resolve(trial / 'fold_0') == str(trial / 'fold_0' / 'best')
    assert resolve(trial / 'fold_0' / 'best') == str(trial / 'fold_0' / 'best')
    with pytest.raises(ValueError, match='one model per fold'):
        resolve(trial)
    assert fold_model(trial, 'aaa') == trial / 'fold_0' / 'best'
    with pytest.raises(KeyError):
        fold_model(trial, 'bbb')


def test_sweep_expands_to_named_trials_with_their_own_folders(tmp_path: Path) -> None:
    path = tmp_path / 'config.yaml'
    path.write_text(
        'name: heron\ntask: layout\nmodel: m\ndata: data/annotation\nfolds: {k: 3, seed: 7}\n'
        'trainer: {learning_rate: 1.0e-4, num_train_epochs: 5}\n'
        'sweep: {learning_rate: [1.0e-5, 1.0e-4], weight_decay: [0.0, 0.1]}\n'
    )
    config = TrainConfig.load(path)
    trials = config.trials()

    assert (config.folds, config.seed) == (3, 7)
    assert len(trials) == 4 and len({t.trial_dir for t in trials}) == 4
    assert trials[0].trainer == {'learning_rate': 1.0e-5, 'num_train_epochs': 5, 'weight_decay': 0.0}
    assert trials[0].trial_name.startswith('lr=1e-05,wd=0.0_')
    assert trials[0].trial_dir.parent == Path('outputs/training/heron')
    assert 'sweep' not in trials[0].settings

    plain = TrainConfig('heron', 'layout', 'm', Path('data')).trials()
    assert len(plain) == 1 and len(plain[0].trial_name) == 6  # the hash alone
