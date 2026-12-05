"""OpenAlbedo learning loop: non-personal signals that make the world albedo map better.

What is collected (and disclosed in the privacy notice):
  * Roof observations: the roof reflectance and material the model estimated for each
    building in an analysed area, with its confidence. Derived from open satellite and map
    data, keyed by building location. No user, IP address or API key is stored with them.
  * Area demand: how often each ~10 km map tile is analysed per day, as a count. It tells
    us where to pre-compute and calibrate next. No identity is stored with it.
  * Roof reports: corrections a person chooses to send ("this roof is solar panels"),
    sent only when they press Send, stored with an anonymous reporter hash, reviewed
    before use.

Nothing here is shown on the website. It is exported for model training with
`scripts/export_training_set.py`.
"""
from .store import LearningStore, get_learning_store

__all__ = ["LearningStore", "get_learning_store"]
