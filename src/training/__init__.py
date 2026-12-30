"""Fine-tuning with k-fold cross-validation on the gold, logged to MLflow; see ``run.py`` and ``cli.py``."""

from .config import TrainConfig

__all__ = ['TrainConfig']
