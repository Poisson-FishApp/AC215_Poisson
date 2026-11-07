"""Location tiers: how close to the angler's state each class is regulated.

regions.csv lists, for each state, the federal lists that apply there and the nearby states (a shared
coast or border). A class is
    home      regulated in the state or in one of its federal lists
    nearby    regulated in a nearby state
    elsewhere neither
non_fish gets the best tier any other class has, so a state with no documents of its own (Oregon)
doesn't tilt photos towards "no fish". States not in regions.csv get no tiers (None): the
classifier then offers every class equally.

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
# From evaluate.py --simulate-states on the iNaturalist test photos (species_v1 classes): home accuracy
# 74.4% -> 81.2%, while confident (>= 70%) answers for species regulated elsewhere stay 91.9% right
# (94.9% with no prior). Stronger penalties add little at home and cost rare visitors (and species
# missing from a state's documents) much more.
WEIGHTS = {"home": 1.0, "nearby": 0.5, "elsewhere": 0.2}


# -- HELPERS --------------------------------------------------
def split(value):
    return [part for part in value.split("|") if part]


def load_regions(path=REGIONS_CSV):
    """state -> {"home": [the state and its federal lists], "nearby": [nearby states]}"""
    regions = pd.read_csv(path, dtype=str, keep_default_na=False)
    return {row["state"]: {"home": [row["state"]] + split(row["federal"]), "nearby": split(row["nearby"])}
            for row in regions.to_dict("records")}


def tiers(classes, state, regions):
    """The tier of each row of classes (a DataFrame with class_key and states columns), or None if
    the state isn't in regions."""
    if state not in regions:
        return None
    home, nearby = set(regions[state]["home"]), set(regions[state]["nearby"])
    result = []
    for states in classes["states"]:
        states = set(split(states))
        if states & home:
            result.append("home")
        elif states & nearby:
            result.append("nearby")
        else:
            result.append("elsewhere")
    is_non_fish = list(classes["class_key"] == "non_fish")
    best = min((TIERS.index(tier) for tier, skip in zip(result, is_non_fish) if not skip), default=0)
    return [TIERS[best] if skip else tier for tier, skip in zip(result, is_non_fish)]


def log_weights(class_tiers, weights=WEIGHTS):
    """What to add to each class's logit: log of its tier's weight."""
    return [math.log(weights[tier]) for tier in class_tiers]
