"""Scheduled refresh of the regulation documents and the RAG index: the rag-refresh Cloud Run Job.

One run, in a fresh clone of the repo (refresh_job.sh makes it, then runs this from its src/llm-rag/):

  1. inputs    `dvc pull docs species`: the documents and species data of the commit being refreshed;
               outputs/ (chunks, embeddings, ITIS cache) from gs://<bucket>/refresh/outputs/
  2. discover  the agent searches every state's agency sites (cli.py --discover) -> candidates.csv
  3. apply     only the changes the review pre-approved: valid, judge confidence >= 0.8, never a
               removal (missing and dead rows) and never an edition matched only by its title
  4. download  Title 50 and every regional document (cli.py --download) into docs/
  5. species   re-chunk, extract species from the documents whose chunks changed, resolve them
  6. version   `dvc add docs species`
  7. index     embed the changed chunks, build the index, check it against the published one (the
               gate below), `dvc push`, then publish it to gs://<bucket>/chromadb/index_<timestamp>/
  8. PR        commit regional_regulations.csv, candidates.csv, docs.dvc, species.dvc and a report
               (logs/refresh/<timestamp>.md) on data-refresh/<timestamp> and open a pull request

The deployed rag-service stays on its pinned RAG_INDEX, so nothing reaches users until a person has
read the PR, merged and tagged it and deployed the new index (the PR lists the commands).

The gate: the new index must not be empty, must keep at least MIN_CHUNK_RATIO of the published
index's chunks, must not lose every chunk of a state that had some, and must keep species tags if
the published one had them. A failed gate publishes nothing, pushes nothing to Git and exits 1.

    python refresh.py                        # every state in state_agencies.csv
    python refresh.py --states Georgia Ohio  # just these states (the rest keep their documents)
    python refresh.py --skip-discover        # re-download the listed documents and rebuild only
    python refresh.py --dry-run              # everything up to the index, without writing anywhere

Needs GCP_PROJECT and GCS_BUCKET_NAME, credentials for Vertex AI and the bucket, and for the PR
GITHUB_TOKEN and GITHUB_REPO (owner/name). See the README's "Scheduled refresh" section.
"""

import argparse
import base64
import datetime
import hashlib
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUTPUTS_PREFIX = "refresh/outputs"  # gs://<bucket>/refresh/outputs/: chunks, embeddings, ITIS cache
RUNS_PREFIX = "refresh/runs"  # gs://<bucket>/refresh/runs/<timestamp>/: report and agent traces
REPORTS_FOLDER = os.path.join("logs", "refresh")
# Not kept between runs: the built index (published on its own) and this run's agent traces (kept per run)
OUTPUTS_EXCLUDE = ("index/", "discover/")
MIN_CHUNK_RATIO = 0.9
DEFAULT_MAX_STEPS = 30  # agent turns per state; more than --discover's 20, for states with many booklets
COMMITTED_FILES = [
    os.path.join("regs_data_input", "regional_regulations.csv"),
    os.path.join("regs_data_input", "candidates.csv"),
    "docs.dvc",
    "species.dvc",
    ".gitignore",
]
CHANGES = ("unchanged", "moved", "replaced", "new", "missing", "dead")
# Who the job's commits are by (the clone has no Git identity configured)
GIT_IDENTITY = ["-c", "user.name=Poisson data refresh", "-c", "user.email=rag-refresh@noreply"]


# ----------------------------------------------------------------------------------- the gate


def check_index(new, previous, min_ratio=MIN_CHUNK_RATIO):
    """Why the new index shouldn't be published (empty list: it passes)."""
    problems = []
    if not new.get("chunks"):
        problems.append("the index has no chunks")
    if not previous:
        return problems
    if new.get("chunks", 0) < min_ratio * previous.get("chunks", 0):
        problems.append(
            f"{new.get('chunks', 0)} chunks, fewer than {min_ratio:.0%} of the published index's {previous['chunks']}"
        )
    lost = sorted(
        state
        for state, count in (previous.get("chunks_by_state") or {}).items()
        if count and not (new.get("chunks_by_state") or {}).get(state)
    )
    if lost:
        problems.append(f"no chunks any more for {', '.join(lost)}")
    if previous.get("species_tagged_chunks") and not new.get("species_tagged_chunks"):
        problems.append("no chunks are tagged with species (the published index has some)")
    return problems


def unchanged_since(new, previous):
    """True if the new index was built from the same documents and species data as the published one."""
    return bool(
        previous
        and new.get("docs_version")
        and new.get("docs_version") == previous.get("docs_version")
        and new.get("species_version") == previous.get("species_version")
        and new.get("chunks") == previous.get("chunks")
    )


# ----------------------------------------------------------------------------------- bucket sync


def md5_base64(path):
    """A file's MD5 the way GCS reports it (blob.md5_hash)."""
    digest = hashlib.md5()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return base64.b64encode(digest.digest()).decode()


def local_files(folder, exclude=()):
    """Relative paths (with /) of the files under folder, skipping those under an excluded prefix."""
    found = set()
    for root, _, files in os.walk(folder):
        for name in files:
            relative = os.path.relpath(os.path.join(root, name), folder).replace(os.sep, "/")
            if not relative.startswith(tuple(exclude)):
                found.add(relative)
    return found


def remote_files(bucket, prefix, exclude=()):
    """{relative path: blob} under gs://bucket/prefix/ (folder placeholder objects skipped)."""
    found = {}
    for blob in bucket.list_blobs(prefix=prefix + "/"):
        relative = blob.name[len(prefix) + 1 :]
        if relative and not relative.endswith("/") and not relative.startswith(tuple(exclude)):
            found[relative] = blob
    return found


def sync_down(bucket, prefix, folder, exclude=()):
    """Copy gs://bucket/prefix/ into folder, skipping files that are already identical. Returns the count copied."""
    copied = 0
    for relative, blob in remote_files(bucket, prefix, exclude).items():
        path = os.path.join(folder, *relative.split("/"))
        if os.path.exists(path) and blob.md5_hash and md5_base64(path) == blob.md5_hash:
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        blob.download_to_filename(path)
        copied += 1
    return copied


def sync_up(bucket, prefix, folder, exclude=(), delete=True):
    """Make gs://bucket/prefix/ a copy of folder: upload new and changed files and, with delete, remove
    files that are no longer in folder. Returns (uploaded, deleted)."""
    remote = remote_files(bucket, prefix, exclude)
    uploaded = deleted = 0
    for relative in sorted(local_files(folder, exclude)):
        path = os.path.join(folder, *relative.split("/"))
        blob = remote.pop(relative, None)
        if blob is not None and blob.md5_hash == md5_base64(path):
            continue
        bucket.blob(f"{prefix}/{relative}").upload_from_filename(path)
        uploaded += 1
    if delete:
        for blob in remote.values():
            blob.delete()
            deleted += 1
    return uploaded, deleted


# ----------------------------------------------------------------------------------- Git and GitHub


def run(command, cwd=None, check=True, quiet=False):
    """Run a command; its output goes to the job's log unless quiet. Returns its stdout."""
    if not quiet:
        print("+", " ".join("<auth header>" if "extraheader" in part.lower() else part for part in command))
    result = subprocess.run(command, cwd=cwd, check=False, capture_output=True, text=True)
    if not quiet and result.stdout.strip():
        print(result.stdout.strip())
    if result.returncode and check:
        # stderr can't hold the token: it's only ever passed in an http.extraHeader config value.
        # Joined on one line, so the log keeps the whole message in one entry (git explains a refused
        # push on the lines after "To <remote>")
        error = " | ".join(line.strip() for line in result.stderr.strip().splitlines() if line.strip())
        raise RuntimeError(f"{command[0]} failed ({result.returncode}): {error[-4000:]}")
    return result.stdout


def git_auth(token):
    """`git -c` options that authenticate to GitHub with a token, without writing it into the remote URL."""
    if not token:
        return []
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return ["-c", f"http.https://github.com/.extraheader=AUTHORIZATION: basic {basic}"]


def pull_request_body(report_markdown, report_path):
    return f"Automated run of the rag-refresh Cloud Run Job. The full report is in `{report_path}`.\n\n" + (
        report_markdown
    )


def open_pull_request(repo, token, head, base, title, body, client=None):
    """Open a pull request with the GitHub REST API; returns its URL."""
    import httpx

    client = client or httpx
    response = client.post(
        f"https://api.github.com/repos/{repo}/pulls",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        json={"title": title, "head": head, "base": base, "body": body, "maintainer_can_modify": True},
        timeout=30,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"GitHub refused the pull request ({response.status_code}): {response.text[:500]}")
    return response.json()["html_url"]


# ----------------------------------------------------------------------------------- the report


def count_changes(rows):
    """{state: {change: count}} from the discovery review's candidate rows."""
    by_state = {}
    for row in rows:
        counts = by_state.setdefault(row["state"], dict.fromkeys(CHANGES, 0))
        counts[row["change"]] = counts.get(row["change"], 0) + 1
    return by_state


def covered_states(regional_rows):
    """The states and territories with at least one regional document (federal regions left out)."""
    return sorted({row["state"] for row in regional_rows if row["state"] and not row["state"].startswith("Federal")})


def build_report(run):
    """The run's report as Markdown. run: the dict main() fills in as it goes."""
    lines = [f"# Regulation refresh {run['stamp']}", ""]
    if run.get("outcome"):
        lines += [f"**Outcome:** {run['outcome']}", ""]

    before, after = run.get("covered_before", []), run.get("covered_after", [])
    added = sorted(set(after) - set(before))
    lines += [
        "## Coverage",
        "",
        f"- States and territories with documents: **{len(after)}** of {run.get('agency_count', '?')} "
        f"(before: {len(before)})" + (f"; new: {', '.join(added)}" if added else ""),
        f"- Regional documents listed: {run.get('documents_before', '?')} -> {run.get('documents_after', '?')}",
        "",
    ]

    if run.get("searched"):
        lines += [
            "## Discovery",
            "",
            f"Searched {len(run['searched'])} states with up to {run['max_steps']} turns each.",
        ]
        changes = run.get("changes", {})
        if changes:
            lines += [
                "",
                "| State | Found again | New | Missing | Dead |",
                "|---|---|---|---|---|",
            ]
            for state, c in sorted(changes.items()):
                found = c["unchanged"] + c["moved"] + c["replaced"]
                lines.append(f"| {state} | {found} | {c['new']} | {c['missing']} | {c['dead']} |")
        if run.get("failed"):
            lines += [
                "",
                "Failed (their earlier candidates are kept): "
                + "; ".join(f"{state}: {error}" for state, error in sorted(run["failed"].items())),
            ]
        lines.append("")

    applied = run.get("applied")
    if applied is not None:
        lines += [
            "## Changes applied to regional_regulations.csv",
            "",
            (", ".join(f"{n} {change}" for change, n in applied.items()) or "None")
            + ". Only pre-approved changes are applied (valid, judge confidence >= 0.8); removals never are.",
            "",
        ]
    if run.get("pending"):
        lines += [
            f"**{run['pending']} candidates need a person** (`regs_data_input/candidates.csv`, approve empty): "
            'missing or dead rows, low-confidence documents and title-only matches. Set approve to "yes" on '
            "the ones to make and run `python cli.py --apply` in a later commit.",
            "",
        ]

    downloads = run.get("downloads")
    if downloads:
        lines += [
            "## Downloads",
            "",
            ", ".join(f"{n} {status}" for status, n in sorted(downloads.items())),
            "",
        ]
        if run.get("failed_downloads"):
            lines += ["Failed (the previous copy is kept): " + "; ".join(run["failed_downloads"]), ""]

    if "species_after" in run:  # set once the species step has run
        lines += [
            "## Species",
            "",
            f"- Species regulated somewhere: {run['species_before']} -> {run['species_after']}",
            f"- Names waiting for a decision in `species/species_review.csv`: {run.get('species_review', 0)}",
            "",
        ]

    index, previous = run.get("index"), run.get("previous_index")
    if index:
        lines += ["## Index", ""]
        lines.append(f"- New: `{index['name']}`, {index['chunks']} chunks, {index['species_tagged_chunks']} tagged")
        if previous:
            lines.append(
                f"- Published before: `{previous['name']}`, {previous['chunks']} chunks, "
                f"{previous.get('species_tagged_chunks', 0)} tagged"
            )
            deltas = []
            old_states, new_states = previous.get("chunks_by_state") or {}, index.get("chunks_by_state") or {}
            for state in sorted(set(old_states) | set(new_states)):
                old, new = old_states.get(state, 0), new_states.get(state, 0)
                if old != new:
                    deltas.append(f"| {state or '(none)'} | {old} | {new} |")
            if deltas:
                lines += ["", "| State | Chunks before | Chunks now |", "|---|---|---|", *deltas]
        lines += [
            "",
            f"- Gate: {'passed' if not run.get('problems') else 'FAILED: ' + '; '.join(run['problems'])}",
            f"- Documents `{index.get('docs_version', '')}`, species `{index.get('species_version', '')}` (DVC)",
            "",
        ]

    if run.get("published"):
        tag_docs, tag_species = run.get("next_docs_tag", "rag_docs_vN"), run.get("next_species_tag", "species_vN")
        lines += [
            "## To promote it",
            "",
            "1. Review the diff: the documents added or replaced in `regional_regulations.csv`, and this report.",
            "2. Try the new index before users see it, e.g. with the root `docker compose` stack: "
            f"`RAG_INDEX={index['name']}` with `CHROMADB_PATH` (see the llm-rag README, Embedded index).",
            f'3. Merge, then tag the merge commit: `git tag -a {tag_docs} -m "RAG documents: refresh '
            f'{run["stamp"]}"` and `git tag -a {tag_species} -m "Species list: refresh {run["stamp"]}"`, '
            f"then `git push origin {tag_docs} {tag_species}`.",
            f"4. Deploy it: set `RAG_INDEX` in `deploy.sh` to `{index['name']}` and run `./deploy.sh rag-service` "
            "(the index carries its species lists).",
            "",
        ]
    return "\n".join(lines).rstrip() + "\n"


# ----------------------------------------------------------------------------------- helpers


def read_csv_rows(path):
    import csv

    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def list_tags(token=None):
    """The repo's tag names: from GitHub (the job's clone is shallow and has none), else the local ones."""
    remote = run(["git", *git_auth(token), "ls-remote", "--tags", "origin"], check=False, quiet=True)
    names = {line.split("refs/tags/", 1)[1].removesuffix("^{}") for line in remote.splitlines() if "refs/tags/" in line}
    return sorted(names) or run(["git", "tag", "--list"], check=False, quiet=True).split()


def next_tag(tags, prefix):
    """The next version tag after the highest <prefix><major> tag, e.g. rag_docs_v5 after rag_docs_v4."""
    import re

    majors = [int(m.group(1)) for tag in tags if (m := re.fullmatch(rf"{re.escape(prefix)}(\d+)(?:\.\d+)*", tag))]
    return f"{prefix}{max(majors, default=0) + 1}"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Refresh the regulation documents and the RAG index")
    parser.add_argument("--states", nargs="+", help="States to search (default: every row of state_agencies.csv)")
    parser.add_argument("--max-steps", type=int, default=int(os.environ.get("REFRESH_MAX_STEPS", DEFAULT_MAX_STEPS)))
    parser.add_argument("--skip-discover", action="store_true", help="Only re-download the listed documents")
    parser.add_argument("--no-pr", action="store_true", help="Publish, but don't push a branch or open a PR")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Build everything locally; write nothing to the bucket, DVC remote or GitHub",
    )
    args = parser.parse_args(argv)
    if not args.states and os.environ.get("REFRESH_STATES"):
        args.states = [s.strip() for s in os.environ["REFRESH_STATES"].split(",") if s.strip()]
    return args


# ----------------------------------------------------------------------------------- the run


class Refresh:
    """One run: its settings, the report it fills in as it goes, and the steps (see the module docstring)."""

    def __init__(self, args, bucket, stamp, cli=None, discover_review=None, agencies=None):
        # Imported here: cli.py needs GCP_PROJECT and Vertex AI credentials at import (tests pass stand-ins)
        if cli is None:
            import cli
        if discover_review is None:
            from regs_data_input import discover_review
        if agencies is None:
            from regs_data_input.discover_tools import load_agencies

            agencies = list(load_agencies())
        import rag_index

        self.cli, self.rag_index, self.discover_review = cli, rag_index, discover_review
        self.args, self.bucket, self.stamp = args, bucket, stamp
        self.agencies = agencies
        run(["git", "rev-parse", "--show-toplevel"], quiet=True)  # DVC and the PR need a Git checkout
        self.report = {"stamp": stamp, "max_steps": args.max_steps, "agency_count": len(self.agencies)}
        self.report_path = os.path.join(REPORTS_FOLDER, f"{stamp}.md")

    def step(self, name):
        self.report["step"] = name
        print(f"\n=== {name} ===")

    def finish(self, outcome, code=0):
        """Write the report (logs/refresh/<stamp>.md, and gs://<bucket>/refresh/runs/<stamp>/) and return code."""
        self.report["outcome"] = outcome
        text = build_report(self.report)
        os.makedirs(REPORTS_FOLDER, exist_ok=True)
        with open(self.report_path, "w", encoding="utf-8") as f:
            f.write(text)
        print("\n" + text)
        if not self.args.dry_run:
            self.bucket.blob(f"{RUNS_PREFIX}/{self.stamp}/report.md").upload_from_filename(self.report_path)
            traces = self.cli.DISCOVER_TRACES_FOLDER
            if os.path.isdir(traces):
                sync_up(self.bucket, f"{RUNS_PREFIX}/{self.stamp}/discover", traces, delete=False)
        return code

    def run(self):
        """All the steps; an exception becomes a report saying which step failed, and exit code 1."""
        try:
            return self.steps()
        except Exception as error:
            import traceback

            traceback.print_exc()
            return self.finish(f"failed during {self.report.get('step')}: {type(error).__name__}: {error}", 1)

    def steps(self):
        cli, args, bucket, report = self.cli, self.args, self.bucket, self.report

        self.step("1. inputs")  # the commit's documents and species data, and what earlier runs left
        run(["dvc", "pull", "docs", "species"])
        print("Restored", sync_down(bucket, OUTPUTS_PREFIX, cli.OUTPUT_FOLDER, OUTPUTS_EXCLUDE), "output files")
        regional = read_csv_rows(cli.REGIONAL_CSV)
        report["covered_before"], report["documents_before"] = covered_states(regional), len(regional)
        report["species_before"] = len(read_csv_rows(cli.SPECIES_CSV))
        previous = report["previous_index"] = self.rag_index.published_metadata(bucket)

        if not args.skip_discover:
            self.step("2. discover")
            rows, failed = cli.discover(args.states, args.max_steps)
            report["searched"] = args.states or self.agencies
            report["changes"], report["failed"] = count_changes(rows), failed
            self.step("3. apply")  # only the pre-approved changes; removals never are
            report["applied"] = self.discover_review.apply()
            report["pending"] = len(read_csv_rows(self.discover_review.CANDIDATES_CSV))
        regional = read_csv_rows(cli.REGIONAL_CSV)
        report["covered_after"], report["documents_after"] = covered_states(regional), len(regional)

        self.step("4. download")
        cli.download()
        manifest = read_csv_rows(os.path.join(cli.DOCS_FOLDER, "regional_regulations", "manifest.csv"))
        report["downloads"] = {}
        for row in manifest:
            key = row.get("change") or row.get("status") or "?"
            report["downloads"][key] = report["downloads"].get(key, 0) + 1
        report["failed_downloads"] = [f"{r['state']}: {r['title']}" for r in manifest if r.get("status") == "failed"]

        self.step("5. species")  # documents whose chunks didn't change are skipped (by fingerprint)
        cli.chunk()
        cli.extract_species()
        cli.resolve_species()
        report["species_after"] = len(read_csv_rows(cli.SPECIES_CSV))
        report["species_review"] = len(read_csv_rows(cli.SPECIES_REVIEW_CSV))

        self.step("6. version")  # pushed to the DVC remote only once the index passes the gate
        run(["dvc", "add", "docs", "species"])

        self.step("7. index")
        cli.embed()
        index = report["index"] = cli.build_index()
        report["problems"] = check_index(index, previous)
        if not args.dry_run:
            # Keep the embeddings for the next run whatever happens, so its Vertex AI calls aren't repeated
            sync_up(bucket, OUTPUTS_PREFIX, cli.OUTPUT_FOLDER, OUTPUTS_EXCLUDE)
        if report["problems"]:
            return self.finish("the new index failed the gate; nothing was published or pushed", 1)
        if args.dry_run:
            return self.finish("dry run: the index passed the gate; nothing was published or pushed")

        if unchanged_since(index, previous):
            outcome = f"same documents and species data as `{previous['name']}`; no new index"
        else:
            self.step("7b. publish")
            run(["dvc", "push"])
            sync_up(bucket, "docs", cli.DOCS_FOLDER)  # gs://<bucket>/docs/ stays the latest download
            print("Published", self.rag_index.publish(bucket, cli.INDEX_FOLDER, index))
            report["published"] = True
            tags = list_tags(os.environ.get("GITHUB_TOKEN"))
            report["next_docs_tag"] = next_tag(tags, "rag_docs_v")
            report["next_species_tag"] = next_tag(tags, "species_v")
            outcome = f"published `{index['name']}`"
        if args.no_pr:
            return self.finish(f"{outcome}; no PR (--no-pr)")
        return self.pull_request(outcome)

    def save_commit(self, files):
        """Upload the last commit as a patch and its files to gs://<bucket>/refresh/runs/<stamp>/pr/."""
        prefix = f"{RUNS_PREFIX}/{self.stamp}/pr/"
        patch = run(["git", "format-patch", "-1", "--stdout"], quiet=True)
        self.bucket.blob(prefix + "changes.patch").upload_from_string(patch, content_type="text/plain")
        for path in [*files, self.report_path]:
            self.bucket.blob(prefix + path.replace(os.sep, "/")).upload_from_filename(path)
        location = f"gs://{self.bucket.name}/{prefix}"
        print("Saved the commit to", location)
        return location

    def branch_from_latest(self, token, base, branch, commit):
        """Make the PR branch: the run's commit on top of the current base branch.

        The run takes hours, and base may have moved meanwhile. A branch on the old base would differ
        from it wherever base changed since, and GitHub refuses a token push whose branch differs in
        .github/workflows/ (unless the token may edit workflows, which this job doesn't need). The
        commit only changes data files, so it applies cleanly unless base changed the same files; then
        the branch stays on the commit the run was built from."""
        try:
            run(["git", *git_auth(token), "fetch", "--depth", "1", "origin", base])
            run(["git", "checkout", "-b", branch, "FETCH_HEAD"])
            run(["git", *GIT_IDENTITY, "cherry-pick", commit])
        except RuntimeError as error:
            print(f"Couldn't put the commit on the latest {base} ({error}); branching from the run's own base")
            run(["git", "cherry-pick", "--abort"], check=False, quiet=True)
            run(["git", "checkout", "-B", branch, commit])

    def pull_request(self, outcome):
        """Commit the new versions, the candidates waiting for a person and the report; open a PR."""
        self.step("8. pull request")
        files = [path for path in COMMITTED_FILES if os.path.exists(path)]
        if not run(["git", "status", "--porcelain", "--", *files], quiet=True).strip():
            return self.finish(f"{outcome}; nothing to commit")
        token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPO")
        if not token or not repo:
            return self.finish(f"{outcome}; no PR: GITHUB_TOKEN and GITHUB_REPO aren't set", 1)

        base = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], quiet=True).strip()
        branch = f"data-refresh/{self.stamp}"
        self.finish(f"{outcome}; waiting for review in this PR")  # writes the report that goes in the commit
        run(["git", "add", "--", *files, self.report_path])
        message = f"Data refresh {self.stamp}: {outcome.replace('`', '')}"
        run(["git", *GIT_IDENTITY, "commit", "-m", message])
        commit = run(["git", "rev-parse", "HEAD"], quiet=True).strip()
        # The commit as a patch, plus its files, in the bucket first: if GitHub refuses the push, the run's
        # results can still be committed by hand (`git am`) instead of being lost with the container
        saved = self.save_commit(files)
        self.branch_from_latest(token, base, branch, commit)
        try:
            run(["git", *git_auth(token), "push", "origin", branch])
        except RuntimeError as error:
            return self.finish(
                f"{outcome}; the PR couldn't be pushed ({error}). The commit is saved at {saved}: "
                f"`gcloud storage cp {saved}changes.patch .` then `git am changes.patch` on a new branch",
                1,
            )
        with open(self.report_path, encoding="utf-8") as f:
            body = pull_request_body(f.read(), f"src/llm-rag/{self.report_path.replace(os.sep, '/')}")
        print("Opened", open_pull_request(repo, token, branch, base, f"Data refresh {self.stamp}", body))
        return 0


def main(argv=None):
    args = parse_args(argv)
    os.chdir(HERE)
    bucket_name = os.environ.get("GCS_BUCKET_NAME")
    if not bucket_name:
        raise SystemExit("GCS_BUCKET_NAME is required (the documents, DVC remote and index live there)")
    if os.path.ismount("docs"):
        raise SystemExit("docs/ is the bucket mount: run refresh.py in its own clone (refresh_job.sh makes one)")
    from google.cloud import storage

    bucket = storage.Client(project=os.environ["GCP_PROJECT"]).bucket(bucket_name)
    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
    return Refresh(args, bucket, stamp).run()


if __name__ == "__main__":
    sys.exit(main())
