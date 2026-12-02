"""refresh.py, the scheduled refresh job: the gate, the bucket sync, the report, the GitHub calls, and a
whole run with stand-ins for the pipeline steps, the bucket, DVC, Git and GitHub (no credentials)."""

import base64
import csv
import hashlib
import json
import os
import sys
from types import SimpleNamespace

import pytest
import rag_index
import refresh

# --- an in-memory bucket with what refresh.py and rag_index.py use ---


class FakeBlob:
    def __init__(self, bucket, name):
        self.bucket, self.name = bucket, name

    @property
    def md5_hash(self):
        data = self.bucket.files.get(self.name)
        return None if data is None else base64.b64encode(hashlib.md5(data).digest()).decode()

    def exists(self):
        return self.name in self.bucket.files

    def upload_from_filename(self, path):
        with open(path, "rb") as f:
            self.bucket.files[self.name] = f.read()
        self.bucket.uploads.append(self.name)

    def upload_from_string(self, text, content_type=None):
        self.bucket.files[self.name] = text.encode()
        self.bucket.uploads.append(self.name)

    def download_to_filename(self, path):
        with open(path, "wb") as f:
            f.write(self.bucket.files[self.name])

    def download_as_text(self):
        if self.name not in self.bucket.files:
            raise FileNotFoundError(self.name)
        return self.bucket.files[self.name].decode()

    def delete(self):
        del self.bucket.files[self.name]


class FakeBucket:
    name = "test-bucket"

    def __init__(self, files=None):
        self.files, self.uploads = dict(files or {}), []

    def blob(self, name):
        return FakeBlob(self, name)

    def list_blobs(self, prefix=""):
        return [FakeBlob(self, name) for name in sorted(self.files) if name.startswith(prefix)]


def index_metadata(name="index_new", chunks=100, tagged=10, by_state=None, docs="d2", species="s2"):
    return {
        "name": name,
        "chunks": chunks,
        "species_tagged_chunks": tagged,
        "chunks_by_state": by_state if by_state is not None else {"Federal": 60, "Georgia": 40},
        "docs_version": docs,
        "species_version": species,
    }


# --- the gate ---


def test_gate_passes_a_first_index_with_chunks():
    assert refresh.check_index(index_metadata(), None) == []


def test_gate_refuses_an_empty_index():
    assert refresh.check_index(index_metadata(chunks=0), None) == ["the index has no chunks"]


def test_gate_refuses_an_index_that_shrank():
    problems = refresh.check_index(index_metadata(chunks=80), index_metadata(chunks=100))
    assert problems == ["80 chunks, fewer than 90% of the published index's 100"]


def test_gate_refuses_an_index_that_lost_a_state():
    new = index_metadata(by_state={"Federal": 100})
    assert refresh.check_index(new, index_metadata()) == ["no chunks any more for Georgia"]


def test_gate_refuses_an_index_that_lost_its_species_tags():
    assert refresh.check_index(index_metadata(tagged=0), index_metadata()) == [
        "no chunks are tagged with species (the published index has some)"
    ]


def test_gate_allows_growth_and_new_states():
    new = index_metadata(chunks=150, by_state={"Federal": 60, "Georgia": 40, "Ohio": 50})
    assert refresh.check_index(new, index_metadata()) == []


def test_unchanged_since_compares_the_data_versions():
    assert refresh.unchanged_since(index_metadata(), index_metadata())
    assert not refresh.unchanged_since(index_metadata(docs="d3"), index_metadata())
    assert not refresh.unchanged_since(index_metadata(species="s3"), index_metadata())
    assert not refresh.unchanged_since(index_metadata(), None)
    assert not refresh.unchanged_since(index_metadata(docs=""), index_metadata(docs=""))  # unversioned


# --- bucket sync ---


def write(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def test_sync_down_copies_new_and_changed_files_only(tmp_path):
    bucket = FakeBucket({"refresh/outputs/a.jsonl": b"A", "refresh/outputs/sub/b.jsonl": b"B", "refresh/x/": b""})
    write(tmp_path / "out" / "a.jsonl", "A")  # already identical
    copied = refresh.sync_down(bucket, "refresh/outputs", str(tmp_path / "out"))
    assert copied == 1
    assert (tmp_path / "out" / "sub" / "b.jsonl").read_text() == "B"


def test_sync_up_mirrors_the_folder(tmp_path):
    bucket = FakeBucket({"docs/same.txt": b"same", "docs/old.txt": b"old", "docs/changed.txt": b"v1"})
    folder = tmp_path / "docs"
    write(folder / "same.txt", "same")
    write(folder / "changed.txt", "v2")
    write(folder / "new" / "n.txt", "n")
    assert refresh.sync_up(bucket, "docs", str(folder)) == (2, 1)
    assert sorted(bucket.files) == ["docs/changed.txt", "docs/new/n.txt", "docs/same.txt"]
    assert bucket.files["docs/changed.txt"] == b"v2"


def test_sync_skips_excluded_prefixes_and_can_keep_remote_files(tmp_path):
    bucket = FakeBucket({"out/keep.txt": b"k"})
    write(tmp_path / "o" / "index" / "big.bin", "x")
    write(tmp_path / "o" / "e.jsonl", "e")
    assert refresh.sync_up(bucket, "out", str(tmp_path / "o"), exclude=("index/",), delete=False) == (1, 0)
    assert sorted(bucket.files) == ["out/e.jsonl", "out/keep.txt"]


# --- Git and GitHub ---


def test_git_auth_puts_the_token_in_a_header_and_run_never_prints_it(capsys):
    options = refresh.git_auth("secret-token")
    assert options[0] == "-c" and "AUTHORIZATION: basic " in options[1]
    assert base64.b64decode(options[1].rsplit(" ", 1)[1]).decode() == "x-access-token:secret-token"
    assert refresh.git_auth("") == []

    # Any command works for the logging (the test image has no git): the header is printed redacted
    assert refresh.run([sys.executable, "-c", "print('done')", *options]).strip() == "done"
    printed = capsys.readouterr().out
    assert "<auth header>" in printed and options[1] not in printed and "done" in printed


def test_run_raises_with_the_error_output():
    with pytest.raises(RuntimeError, match=r"failed \(3\): To remote \| ! \[remote rejected\] reason"):
        refresh.run(
            [
                sys.executable,
                "-c",
                "import sys; sys.stderr.write('To remote\\n ! [remote rejected] reason\\n'); sys.exit(3)",
            ],
            quiet=True,
        )
    assert refresh.run([sys.executable, "-c", "import sys; sys.exit(3)"], check=False, quiet=True) == ""


def test_next_tag_counts_major_versions():
    tags = ["rag_docs_v2", "rag_docs_v3.0", "rag_docs_v4", "species_v1.2", "dataset_v2"]
    assert refresh.next_tag(tags, "rag_docs_v") == "rag_docs_v5"
    assert refresh.next_tag(tags, "species_v") == "species_v2"
    assert refresh.next_tag([], "rag_docs_v") == "rag_docs_v1"


def test_open_pull_request_posts_to_the_repo():
    calls = []

    class Client:
        def post(self, url, headers, json, timeout):
            calls.append((url, headers, json))
            return SimpleNamespace(status_code=201, json=lambda: {"html_url": "https://github.com/o/r/pull/7"})

    url = refresh.open_pull_request("o/r", "tok", "data-refresh/x", "main", "Title", "Body", client=Client())
    assert url == "https://github.com/o/r/pull/7"
    ((posted, headers, body),) = calls
    assert posted == "https://api.github.com/repos/o/r/pulls" and headers["Authorization"] == "Bearer tok"
    assert body["head"] == "data-refresh/x" and body["base"] == "main"


def test_open_pull_request_reports_a_refusal():
    class Client:
        def post(self, *args, **kwargs):
            return SimpleNamespace(status_code=422, text="A pull request already exists")

    with pytest.raises(RuntimeError, match="422"):
        refresh.open_pull_request("o/r", "tok", "h", "main", "t", "b", client=Client())


# --- the report ---


def test_counts_and_coverage():
    rows = [{"state": "Ohio", "change": "new"}, {"state": "Ohio", "change": "new"}, {"state": "Iowa", "change": "dead"}]
    assert refresh.count_changes(rows)["Ohio"]["new"] == 2 and refresh.count_changes(rows)["Iowa"]["dead"] == 1
    regional = [{"state": "Ohio"}, {"state": "Federal - Atlantic"}, {"state": "Iowa"}, {"state": "Ohio"}]
    assert refresh.covered_states(regional) == ["Iowa", "Ohio"]


def test_report_lists_coverage_changes_and_how_to_promote():
    text = refresh.build_report(
        {
            "stamp": "20261201T000000Z",
            "outcome": "published `index_new`",
            "agency_count": 61,
            "covered_before": ["Georgia"],
            "covered_after": ["Georgia", "Ohio"],
            "documents_before": 1,
            "documents_after": 3,
            "searched": ["Georgia", "Ohio"],
            "max_steps": 30,
            "changes": {"Ohio": dict.fromkeys(refresh.CHANGES, 0) | {"new": 2}},
            "failed": {"Iowa": "APIError: quota"},
            "applied": {"new": 2},
            "pending": 3,
            "downloads": {"new": 2, "unchanged": 1},
            "failed_downloads": ["Ohio: Lake rules"],
            "species_before": 10,
            "species_after": 12,
            "species_review": 4,
            "index": index_metadata(chunks=150, by_state={"Federal": 60, "Georgia": 40, "Ohio": 50}),
            "previous_index": index_metadata(name="index_old"),
            "problems": [],
            "published": True,
            "next_docs_tag": "rag_docs_v5",
            "next_species_tag": "species_v2",
        }
    )
    assert "**2** of 61 (before: 1); new: Ohio" in text
    assert "| Ohio | 0 | 2 | 0 | 0 |" in text and "Iowa: APIError: quota" in text
    assert "**3 candidates need a person**" in text
    assert "Failed (the previous copy is kept): Ohio: Lake rules" in text
    assert "| Ohio | 0 | 50 |" in text and "Gate: passed" in text
    assert "git tag -a rag_docs_v5" in text and "RAG_INDEX` in `deploy.sh` to `index_new`" in text


def test_parse_args_reads_states_from_the_environment(monkeypatch):
    monkeypatch.setenv("REFRESH_STATES", "Georgia, New York")
    monkeypatch.setenv("REFRESH_MAX_STEPS", "12")
    args = refresh.parse_args([])
    assert args.states == ["Georgia", "New York"] and args.max_steps == 12
    assert refresh.parse_args(["--states", "Ohio"]).states == ["Ohio"]


# --- a whole run, with stand-ins ---


def write_csv(path, rows, columns):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


class FakePipeline:
    """cli.py's steps, writing small files where the real ones do; records the order they ran in."""

    OUTPUT_FOLDER = "outputs"
    DOCS_FOLDER = "docs"
    INDEX_FOLDER = os.path.join("outputs", "index")
    DISCOVER_TRACES_FOLDER = os.path.join("outputs", "discover")
    REGIONAL_CSV = os.path.join("regs_data_input", "regional_regulations.csv")
    SPECIES_CSV = os.path.join("species", "species.csv")
    SPECIES_REVIEW_CSV = os.path.join("species", "species_review.csv")

    def __init__(self, chunks=150, fail_in=None):
        self.calls, self.chunks, self.fail_in = [], chunks, fail_in

    def step(self, name):
        self.calls.append(name)
        if name == self.fail_in:
            raise RuntimeError(f"{name} broke")

    def discover(self, states, max_steps):
        self.step("discover")
        write(os.path.join(self.DISCOVER_TRACES_FOLDER, "Ohio.json"), "{}")
        return [{"state": "Ohio", "change": "new"}], {}

    def download(self):
        self.step("download")
        columns = ["state", "title", "file", "change", "status"]
        rows = [{"state": "Ohio", "title": "Ohio rules", "file": "ohio.txt", "change": "new", "status": "success"}]
        write_csv(os.path.join("docs", "regional_regulations", "manifest.csv"), rows, columns)
        write(os.path.join("docs", "regional_regulations", "ohio.txt"), "Ohio rules")

    def chunk(self):
        self.step("chunk")

    def extract_species(self):
        self.step("extract_species")

    def resolve_species(self):
        self.step("resolve_species")
        write_csv(self.SPECIES_CSV, [{"class_key": "walleye"}, {"class_key": "muskellunge"}], ["class_key"])
        write_csv(self.SPECIES_REVIEW_CSV, [{"name": "sheepshead"}], ["name"])

    def embed(self):
        self.step("embed")
        write(os.path.join("outputs", "embeddings-ohio.jsonl"), "{}\n")

    def build_index(self):
        self.step("build_index")
        write(os.path.join(self.INDEX_FOLDER, "chroma.sqlite3"), "db")
        return index_metadata(chunks=self.chunks, by_state={"Federal": 60, "Georgia": 40, "Ohio": self.chunks - 100})


class FakeReview:
    CANDIDATES_CSV = os.path.join("regs_data_input", "candidates.csv")

    def apply(self):
        rows = refresh.read_csv_rows(FakePipeline.REGIONAL_CSV) + [
            {"state": "Ohio", "title": "Ohio rules", "link": "x"}
        ]
        write_csv(FakePipeline.REGIONAL_CSV, rows, ["state", "title", "link"])
        write_csv(self.CANDIDATES_CSV, [{"state": "Ohio", "change": "missing"}], ["state", "change"])
        return {"new": 1}


@pytest.fixture
def job(tmp_path, monkeypatch):
    """A run in tmp_path with a published index_old, recording commands, uploads and pull requests."""
    monkeypatch.chdir(tmp_path)
    write_csv(
        FakePipeline.REGIONAL_CSV, [{"state": "Georgia", "title": "Guide", "link": "g"}], ["state", "title", "link"]
    )
    write_csv(FakePipeline.SPECIES_CSV, [{"class_key": "walleye"}], ["class_key"])
    write("docs.dvc", "outs:\n- md5: d1.dir\n")
    old = index_metadata(name="index_old", docs="d1", species="s1")
    bucket = FakeBucket(
        {
            "chromadb/LATEST": b"index_old",
            "chromadb/index_old/index.json": json.dumps(old).encode(),
            "refresh/outputs/embeddings-georgia.jsonl": b"{}\n",
        }
    )
    commands, pulls, push = [], [], {"refused": False, "conflict": False}

    def fake_run(command, cwd=None, check=True, quiet=False):
        commands.append(command)
        if command[0] == "git" and "push" in command and push["refused"]:
            raise RuntimeError("git failed (1): To https://github.com/o/r.git | ! [remote rejected] (rule)")
        if command[0] == "git" and "cherry-pick" in command and "--abort" not in command and push["conflict"]:
            raise RuntimeError("git failed (1): CONFLICT (content): regional_regulations.csv")
        if command[:2] == ["git", "format-patch"]:
            return "From abc\nSubject: [PATCH] Data refresh\n"
        if command[:3] == ["git", "status", "--porcelain"]:
            return " M docs.dvc\n"
        if command == ["git", "rev-parse", "HEAD"]:
            return "c0ffee\n"
        if command[:2] == ["git", "rev-parse"]:
            return "main\n"
        if "ls-remote" in command:
            return "abc\trefs/tags/rag_docs_v4\nabd\trefs/tags/species_v1.2\n"
        return ""

    monkeypatch.setattr(refresh, "run", fake_run)
    monkeypatch.setattr(refresh, "open_pull_request", lambda *a: pulls.append(a) or "https://github.com/o/r/pull/9")
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.setenv("GITHUB_REPO", "o/r")
    monkeypatch.delenv("REFRESH_STATES", raising=False)

    def start(*argv, pipeline=None):
        pipeline = pipeline or FakePipeline()
        args = refresh.parse_args(list(argv))
        r = refresh.Refresh(args, bucket, "20261201T000000Z", pipeline, FakeReview(), ["Georgia", "Ohio"])
        code = r.run()
        return SimpleNamespace(code=code, report=r.report, pipeline=pipeline)

    return SimpleNamespace(start=start, bucket=bucket, commands=commands, pulls=pulls, push=push, tmp=tmp_path)


def test_a_run_publishes_the_index_then_opens_a_pull_request(job):
    result = job.start()
    assert result.code == 0
    assert result.pipeline.calls == [
        "discover",
        "download",
        "chunk",
        "extract_species",
        "resolve_species",
        "embed",
        "build_index",
    ]
    dvc = [c for c in job.commands if c[0] == "dvc"]
    assert dvc == [["dvc", "pull", "docs", "species"], ["dvc", "add", "docs", "species"], ["dvc", "push"]]

    # The documents and the index are published; the deployed service is untouched (it's pinned)
    assert job.bucket.files["chromadb/LATEST"] == b"index_new"
    assert "chromadb/index_new/index.tar.gz" in job.bucket.files
    assert "docs/regional_regulations/ohio.txt" in job.bucket.files
    assert "refresh/outputs/embeddings-ohio.jsonl" in job.bucket.files
    assert "refresh/outputs/index/chroma.sqlite3" not in job.bucket.files  # not kept between runs
    assert "refresh/runs/20261201T000000Z/report.md" in job.bucket.files
    assert "refresh/runs/20261201T000000Z/discover/Ohio.json" in job.bucket.files

    # The PR: a branch with the data files and the report, pushed with the token in a header
    git = [c for c in job.commands if c[0] == "git"]
    # Committed, then put on top of the latest main (main may have moved during the run)
    after_commit = git[next(i for i, c in enumerate(git) if "commit" in c) :]
    fetch = next(c for c in after_commit if "fetch" in c)
    assert fetch[-4:] == ["--depth", "1", "origin", "main"] and "extraheader" in fetch[2]
    assert ["git", "checkout", "-b", "data-refresh/20261201T000000Z", "FETCH_HEAD"] in after_commit
    assert any(c[-2:] == ["cherry-pick", "c0ffee"] for c in after_commit)
    added = next(c for c in git if c[1] == "add")
    assert os.path.join("regs_data_input", "regional_regulations.csv") in added and "docs.dvc" in added
    assert os.path.join("logs", "refresh", "20261201T000000Z.md") in added
    push = next(c for c in git if "push" in c)
    assert push[-2:] == ["origin", "data-refresh/20261201T000000Z"] and "extraheader" in push[2]
    ((repo, token, head, base, title, body),) = job.pulls
    assert (repo, head, base) == ("o/r", "data-refresh/20261201T000000Z", "main")
    assert "git tag -a rag_docs_v5" in body and "species_v2" in body

    report = (job.tmp / "logs" / "refresh" / "20261201T000000Z.md").read_text(encoding="utf-8")
    assert "**2** of 2 (before: 1); new: Ohio" in report  # of the stand-in agency list's 2
    assert "Species regulated somewhere: 1 -> 2" in report and "species_review.csv`: 1" in report


def test_the_commit_is_saved_to_the_bucket_before_the_push(job):
    assert job.start().code == 0
    saved = "refresh/runs/20261201T000000Z/pr/"
    assert job.bucket.files[saved + "changes.patch"].startswith(b"From abc")
    assert saved + "regs_data_input/regional_regulations.csv" in job.bucket.files
    assert saved + "logs/refresh/20261201T000000Z.md" in job.bucket.files


def test_a_conflict_with_the_latest_main_branches_from_the_runs_base(job):
    job.push["conflict"] = True
    assert job.start().code == 0
    git = [c for c in job.commands if c[0] == "git"]
    assert ["git", "cherry-pick", "--abort"] in git
    assert ["git", "checkout", "-B", "data-refresh/20261201T000000Z", "c0ffee"] in git
    assert job.pulls  # still pushed and opened


def test_a_refused_push_keeps_the_runs_results(job):
    job.push["refused"] = True
    result = job.start()
    assert result.code == 1 and not job.pulls
    outcome = result.report["outcome"]
    assert "the PR couldn't be pushed" in outcome and "remote rejected" in outcome
    assert "gs://test-bucket/refresh/runs/20261201T000000Z/pr/changes.patch" in outcome
    assert "refresh/runs/20261201T000000Z/pr/changes.patch" in job.bucket.files
    assert job.bucket.files["chromadb/LATEST"] == b"index_new"  # the index itself was published


def test_a_failed_gate_publishes_nothing(job):
    result = job.start(pipeline=FakePipeline(chunks=50))  # half the published index's chunks
    assert result.code == 1
    assert "failed the gate" in result.report["outcome"]
    assert job.bucket.files["chromadb/LATEST"] == b"index_old"
    assert ["dvc", "push"] not in job.commands and not job.pulls
    assert "docs/regional_regulations/ohio.txt" not in job.bucket.files
    # The embeddings are still kept, so the next run doesn't pay for them again
    assert "refresh/outputs/embeddings-ohio.jsonl" in job.bucket.files


def test_a_dry_run_writes_nothing(job):
    before = dict(job.bucket.files)
    result = job.start("--dry-run", "--states", "Ohio")
    assert result.code == 0 and "dry run" in result.report["outcome"]
    assert job.bucket.files == before and not job.pulls
    assert result.report["searched"] == ["Ohio"]


def test_skip_discover_only_rebuilds(job):
    result = job.start("--skip-discover", "--no-pr")
    assert result.code == 0 and "discover" not in result.pipeline.calls
    assert "no PR (--no-pr)" in result.report["outcome"] and not job.pulls


def test_a_crash_is_reported_with_its_step(job):
    result = job.start(pipeline=FakePipeline(fail_in="download"))
    assert result.code == 1
    assert result.report["outcome"] == "failed during 4. download: RuntimeError: download broke"
    assert "refresh/runs/20261201T000000Z/report.md" in job.bucket.files


def test_published_metadata_without_an_index():
    assert rag_index.published_metadata(FakeBucket()) is None
