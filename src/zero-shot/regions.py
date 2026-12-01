"""Location tiers: how likely each class is in the angler's state.

classes.csv (written by gbif_pools.py) gives each class the states where it is
    home      in the state's pool (recorded there in GBIF, or regulated there), or on a federal list
              that applies there
    nearby    in the pool of a neighbouring state (sharing a border, or listed as nearby in regions.csv)
and everywhere else it is elsewhere. non_fish is home everywhere. regions.csv lists each documented
state's federal lists and the nearby states that don't share a border (the Gulf states); only
gbif_pools.py reads it. A state no class is home in gets no tiers (None): the classifier then offers
every class equally.

The classifier multiplies each class's probability by its tier's weight (adds log(weight) to its
logit) and renormalises. Nothing is removed: a clear photo of a rare visitor can still win.
"""

# -- IMPORTS ----------------------------------------------
import math
import os

import pandas as pd

# -- CONFIG -----------------------------------------------
REGIONS_CSV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "regions.csv")
TIERS = ["home", "nearby", "elsewhere"]
# From evaluate.py --simulate-states on the iNaturalist test photos (1,960 GBIF tiered classes, 51
# states): home accuracy 68.9% -> 77.7%, nearby 69.7% -> 72.2%, while confident (>= 70%) answers for
# species found elsewhere stay 93.1% right (95.5% with no prior). Elsewhere 0.1 adds 1.2 points at
# home but costs rare visitors 3.2; stronger penalties cost them much more.
WEIGHTS = {"home": 1.0, "nearby": 0.5, "elsewhere": 0.2}


# -- HELPERS --------------------------------------------------
def split(value):
    return [part for part in value.split("|") if part]


def load_regions(path=REGIONS_CSV):
    """state -> {"home": [the state and its federal lists], "nearby": [nearby states]}"""
    regions = pd.read_csv(path, dtype=str, keep_default_na=False)
    return {
        row["state"]: {"home": [row["state"]] + split(row["federal"]), "nearby": split(row["nearby"])}
        for row in regions.to_dict("records")
    }


def states(classes):
    """The states with a location prior: every state some class is home in."""
    return sorted(set().union(*(split(value) for value in classes["home_states"])))


def tiers(classes, state):
    """The tier of each row of classes (a DataFrame with home_states and nearby_states columns) for
    an angler in state, or None if no class is home there."""
    if state not in states(classes):
        return None
    return [
        "home" if state in split(home) else "nearby" if state in split(nearby) else "elsewhere"
        for home, nearby in zip(classes["home_states"], classes["nearby_states"])
    ]


def log_weights(class_tiers, weights=WEIGHTS):
    """What to add to each class's logit: log of its tier's weight."""
    return [math.log(weights[tier]) for tier in class_tiers]
