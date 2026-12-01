#!/usr/bin/env python
"""The zero-shot pipeline in one place (the zero-shot-cli container's entry point).

Each step runs one of the scripts in this folder; given several, they run in this order:
    --upload-model   copy the pinned BioCLIP 2 revision from Hugging Face into the bucket (once per revision)
    --fetch-model    download the weights from the bucket into models/ (once per machine)
    --pull-data      dvc pull geo/, fishbase/ and gbif/ (the versions the checked-out .dvc files name)
    --classes [CSV]  build_classes.py: rag_classes.csv and rag_groups.csv from the RAG's species list
    --waters         coastal_regions.py: geo/state_waters.json
    --jurisdictions  jurisdictions.py: geo/jurisdictions.geojson (states, federal regions; for locate.py)
    --gbif           gbif_species.py run: new GBIF downloads (hours; only after changing the request)
    --pools          gbif_pools.py: classes.csv
    --evaluate       evaluate.py on the iNaturalist test photos, all classes, with the state simulation
                     (and real locations, once inat_locations.py has written observation_locations.csv)
    --publish        release.py: upload a release for zero-shot-deploy (needs classes.csv committed)
    --pipeline       --fetch-model, --pull-data, --pools and --evaluate: classes.csv and its scores from
                     the versioned data, with no GBIF requests (publishing stays a separate decision)

Usage (in the container, or with uv run):
    python cli.py --pipeline
    python cli.py --fetch-model --evaluate --data data/combined_latest_test
"""

# -- IMPORTS ----------------------------------------------
import argparse
import os
import subprocess
import sys

import model_store

# -- CONFIG -----------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATA = os.path.join("data", "combined_latest_test")
DVC_FILES = ["geo.dvc", "fishbase.dvc", "gbif.dvc"]


# -- HELPERS --------------------------------------------------
def run(*command):
    print(f"\n$ {' '.join(command)}", flush=True)
    subprocess.run(command, cwd=HERE, check=True)


def script(name, *args):
    run(sys.executable, name, *args)


def evaluate(data, required):
    if not os.path.isdir(os.path.join(HERE, data)):
        message = f"No test photos in {data} (see README: Evaluate on a test split)"
        if required:
            raise SystemExit(message)
        print(f"\nSkipping --evaluate: {message}")
        return
    # Real locations too, once inat_locations.py has written them
    located = ["--locations"] if os.path.exists(os.path.join(HERE, data, "observation_locations.csv")) else []
    script("evaluate.py", data, "--source", "inaturalist", "--classes", "all", "--simulate-states", *located)


# -- MAIN --------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--upload-model", action="store_true", help="Hugging Face -> bucket (pinned revision)")
    parser.add_argument("--fetch-model", action="store_true", help="bucket -> models/")
    parser.add_argument("--pull-data", action="store_true", help="dvc pull geo/, fishbase/, gbif/")
    parser.add_argument(
        "--classes",
        nargs="?",
        const="",
        metavar="SPECIES_CSV",
        help="build_classes.py (default species list unless one is given)",
    )
    parser.add_argument("--waters", action="store_true", help="coastal_regions.py")
    parser.add_argument("--jurisdictions", action="store_true", help="jurisdictions.py")
    parser.add_argument("--gbif", action="store_true", help="gbif_species.py run (new GBIF downloads)")
    parser.add_argument("--pools", action="store_true", help="gbif_pools.py -> classes.csv")
    parser.add_argument("--evaluate", action="store_true", help="evaluate.py with all classes")
    parser.add_argument("--data", default=DEFAULT_DATA, help=f"test split for --evaluate (default {DEFAULT_DATA})")
    parser.add_argument("--publish", action="store_true", help="release.py: upload a release for zero-shot-deploy")
    parser.add_argument("--pipeline", action="store_true", help="--fetch-model --pull-data --pools --evaluate")
    args = parser.parse_args()
    if not any(v not in (None, False) for k, v in vars(args).items() if k != "data"):
        parser.print_help()
        return
    if args.pipeline:
        args.fetch_model = args.pull_data = args.pools = True

    if args.upload_model:
        model_store.upload_model()
    if args.fetch_model:
        model_store.fetch_model()
    if args.pull_data:
        run("dvc", "pull", *DVC_FILES)
    if args.classes is not None:
        script("build_classes.py", *([args.classes] if args.classes else []))
    if args.waters:
        script("coastal_regions.py")
    if args.jurisdictions:
        script("jurisdictions.py")
    if args.gbif:
        script("gbif_species.py", "run")
    if args.pools:
        script("gbif_pools.py")
    if args.evaluate or args.pipeline:
        evaluate(args.data, required=args.evaluate)
    if args.publish:
        import release  # loads BioCLIP, so only when needed

        release.publish()


if __name__ == "__main__":
    main()
