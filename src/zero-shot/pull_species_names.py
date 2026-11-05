#!/usr/bin/env python
"""
- Mapping common names to scientific names
- Used to create candidate class list for zero-shot classification
- Can be updated to align with all available fish in the regulations


Usage:
    
"""

# -- IMPORTS ----------------------------------------------
import requests

# -- CONFIG -----------------------------------------------
test_key = "dolphinfish" # <--------- PLACEHOLDER FOR TESTING
API_URL = "https://www.itis.gov/ITISWebService/jsonservice"

# -- HELPERS ----------------------------------------------
def search_common_name(search_key):
    """Return [(common name, tsn), ...] for English ITIS common names matching search_key."""
    response = requests.get(f"{API_URL}/searchByCommonName", 
                            params={"srchKey": search_key}, 
                            timeout=30)
    response.raise_for_status() # check for error
    matches = response.json()["commonNames"]
    return [(m["commonName"], m["tsn"]) for m in matches if m and m["language"] == "English"]

def scientific_name(tsn):
    """Return [(scientific name, tsn)] from TSN or None if the TSN is a genus/family."""
    response = requests.get(f"{API_URL}/getScientificNameFromTSN", 
                            params={"tsn": tsn}, 
                            timeout=30)
    response.raise_for_status() # check for error
    data = response.json()
    return data["combinedName"] if data["unitName2"] else None

def sci_name_dict(search_key):
    names = {common: scientific_name(tsn) for common, tsn in search_common_name(search_key)}
    return {common: sci for common, sci in names.items() if sci}


# -- MAIN -------------------------------------------------
if __name__ == "__main__":
    print(sci_name_dict(test_key))