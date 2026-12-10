"""Summarize every EMBER Dandiset for the BBQS dashboards.

One record per Dandiset, keyed by its ID, says what it is, what it holds and how far its
standardization has got. It joins three public sources:

- EMBER's API, for which Dandisets are live, whether each is open, its draft's validation status,
  its asset count and size, and when it last changed. The API decides what is live, because the
  bucket keeps the manifests of Dandisets that have since been deleted.
- EMBER's bucket, for each open Dandiset's draft metadata (title, contributors, awards, species,
  approaches) and its draft asset manifest, whose paths give the subjects, the sessions per
  subject, the NWB modalities and the BIDS datatypes without opening any file.
- ASH, the BBQS Automated Standardization Helper, which converts each lab's raw uploads (its
  incoming Dandiset) into NWB or BIDS (its standardized Dandiset). Its project registry, the
  conversion state its tracking dataset keeps for each project, and its issues, which are where
  standardized output is reviewed, are all public on GitHub.

ASH converts into production EMBER, so its projects and issues name production Dandisets. On any
other archive, such as EMBER's sandbox, whose Dandisets reuse the same IDs, the ASH status is left
out rather than attached to the wrong Dandisets.

Only what an anonymous reader can already see is published. The API client is tokenless, so its
listing holds only open Dandisets, and the open check below repeats that rule, so a run that
holds a credential anyway publishes nothing more. An embargoed Dandiset appears only when ASH
names it, and then with nothing but its ASH status and issues.

The cache is accumulative, like its DANDI siblings. The archive reads are a few per Dandiset, and
`limit` is how many Dandisets a run reads, never-read first and then oldest-read first, as the
`<stem>_checked_at` side output records. A Dandiset this run did not reach, or could not read,
keeps its last summary, and one the archive and ASH have both stopped naming is dropped. The ASH
status is a fixed handful of reads, refreshed for every record on every run.
"""

import collections
import datetime
import re
import statistics
import typing

import dandi.exceptions
import dandi_cache_utils as dandi_cache
import requests
import requests.adapters

#: The side output: when each Dandiset was last read, which orders the batch once there are more
#: Dandisets than one run reads.
CHECKED_AT = "dashboard_summaries_checked_at.jsonl"

#: One S3 connection per worker. A smaller pool makes the surplus workers redo the TLS handshake.
WORKERS = 8

#: The archive ASH converts into, and the only one whose Dandisets its status describes.
ASH_ARCHIVE = "ember"
ASH_PROJECTS_URL = "https://raw.githubusercontent.com/brain-bbqs/bbqs-ash/main/dispatch/projects.json"
ASH_STATE_URL = "https://raw.githubusercontent.com/brain-bbqs/data-ingest-runner-tracking/records/state/{name}.json"
ASH_ISSUES_URL = "https://api.github.com/repos/brain-bbqs/bbqs-ash/issues"
GITHUB_PAGE_SIZE = 100

#: All that is published about a Dandiset an anonymous reader cannot open.
EMBARGOED = {"access": "embargoed"}

DANDISET_ID = re.compile(r"\b\d{6}\b")
SUBJECT = re.compile(r"(?:^|[/_])sub-([^_/.]+)")
SESSION = re.compile(r"(?:^|[/_])ses-([^_/.]+)")

#: An NIH award number such as `1R34DA059723-01`: the application type, the activity code, the
#: institute or center, and the serial number. The institute is matched against NIH's own codes, so
#: another funder's number of the same shape is not read as an NIH one.
NIH_AWARD = re.compile(
    r"(?<![A-Z0-9])\d?(?P<activity>[A-Z]\d{2})?"
    r"(?P<institute>AA|AG|AI|AR|AT|CA|DA|DC|DE|DK|EB|ES|EY|GM|HD|HG|HL|LM|MD|MH|NR|NS|OD|RM|TR|TW)"
    r"(?P<serial>\d{6})(?!\d)"
)

#: The modalities `dandi organize` names an NWB file with, as in `sub-1_ses-2_ecephys+image.nwb`.
NWB_MODALITIES = frozenset({"behavior", "ecephys", "icephys", "image", "ogen", "ophys", "retinotopy"})

#: The BIDS datatype folders, as in `sub-1/ses-2/beh/`, with the ones the animal BEPs add.
BIDS_DATATYPES = frozenset(
    {
        "anat",
        "beh",
        "dwi",
        "ecephys",
        "eeg",
        "fmap",
        "func",
        "icephys",
        "ieeg",
        "meg",
        "micr",
        "motion",
        "mrs",
        "nirs",
        "perf",
        "pet",
    }
)


def main() -> None:
    dataset, arguments = dandi_cache.open_dataset()
    api_client = dandi_cache.api.client()
    s3_client = dandi_cache.s3.anonymous_client(max_pool_connections=WORKERS)
    github = _github_session()

    records = dataset.read_output_lookup()
    checked_at = dataset.read_output_lookup(CHECKED_AT)

    def read(dandiset_id: str, /) -> tuple[str, dict | None] | None:
        """`(dandiset_id, summary)`, with no summary for a Dandiset that is gone, or `None` if it could not be read."""
        try:
            summary = _summarize(dandiset_id, api_client=api_client, s3_client=s3_client)
        except Exception:
            dandi_cache.logger.exception("Could not read Dandiset %s, so its last summary is kept.", dandiset_id)
            return None
        return dandiset_id, summary

    def build() -> list[dict]:
        if dataset.config.archive == ASH_ARCHIVE:
            ash = _read_ash(github)
            issues = _read_issues(github)
        else:
            dandi_cache.logger.info(
                "ASH works on %s, not %s, so the ASH status is left out.", ASH_ARCHIVE, dataset.config.archive
            )
            ash, issues = {}, {}
        listing = api_client.paginate("/dandisets/", params={"draft": "true", "empty": "true"})
        open_ids = {entry["identifier"] for entry in listing if entry["embargo_status"] == "OPEN"}
        universe = sorted(open_ids | set(ash))

        # The limit bounds the reads, not the results. A Dandiset never read comes first, so a new
        # one is picked up promptly, and the rest follow oldest-read first.
        limit = dataset.limit(arguments.limit)
        batch = dandi_cache.select_new(universe, checked_at, limit=limit)
        if limit is None or len(batch) < limit:
            batch += dandi_cache.select_stale(
                [dandiset_id for dandiset_id in universe if dandiset_id in checked_at],
                checked_at,
                limit=None if limit is None else limit - len(batch),
            )
        dandi_cache.logger.info("Reading %d of %d Dandisets this run.", len(batch), len(universe))

        results = [result for result in dandi_cache.s3.concurrent_map(read, batch, max_workers=WORKERS) if result]
        if batch and not results:
            message = (
                "No Dandiset could be read. EMBER's API or bucket may be unreachable, or their layout may have changed."
            )
            raise RuntimeError(message)

        for dandiset_id, summary in results:
            if summary is None:
                records.pop(dandiset_id, None)
            else:
                records[dandiset_id] = summary
        today = datetime.datetime.now(tz=datetime.UTC).date().isoformat()
        checked_at.update(dict.fromkeys((dandiset_id for dandiset_id, _ in results), today))

        for dandiset_id in set(records) - set(universe):
            del records[dandiset_id]
        for dandiset_id, record in records.items():
            record["ash"] = ash.get(dandiset_id, [])
            record["issues"] = issues.get(dandiset_id, [])

        dandi_cache.log_progress(sum(1 for dandiset_id in universe if dandiset_id in checked_at), len(universe))
        return [{dandiset_id: records[dandiset_id]} for dandiset_id in sorted(records)]

    dandi_cache.run_full_rebuild(dataset, build=build)
    dataset.write_output_lookup(checked_at, CHECKED_AT)


def _summarize(dandiset_id: str, /, *, api_client, s3_client) -> dict | None:
    """What the dashboards show for one Dandiset, `EMBARGOED` if it is not open, `None` if it is gone."""
    try:
        dandiset = api_client.get(f"/dandisets/{dandiset_id}/", quiet_statuses=(401, 403, 404))
    except dandi.exceptions.HTTP404Error:
        return None
    except requests.HTTPError as error:
        # The API answers an anonymous reader of an embargoed Dandiset with 401 rather than 404.
        if error.response is None or error.response.status_code not in (401, 403):
            raise
        return dict(EMBARGOED)
    if dandiset["embargo_status"] != "OPEN":
        return dict(EMBARGOED)

    # A Dandiset created moments ago may not have its manifests in the bucket yet.
    metadata = dandi_cache.s3.dandiset_metadata(s3_client, dandiset_id) or {}
    assets = dandi_cache.s3.dandiset_assets(s3_client, dandiset_id) or []
    assets_summary = metadata.get("assetsSummary", {})
    draft = dandiset["draft_version"]
    published = dandiset.get("most_recent_published_version")

    summary = {
        "access": "open",
        "name": draft["name"],
        "url": metadata.get("url"),
        "status": draft["status"],
        "created": dandiset["created"],
        "modified": draft["modified"],
        "latest_published_version": None if published is None else published["version"],
        "contributors": [
            {"name": " ".join(contributor["name"].split()), "roles": contributor.get("roleName", [])}
            for contributor in metadata.get("contributor", [])
            if contributor.get("schemaKey") == "Person" and contributor.get("name")
        ],
        "awards": _awards(metadata),
        "species": _names(assets_summary.get("species")),
        "approaches": _names(assets_summary.get("approach")),
        "measurement_techniques": _names(assets_summary.get("measurementTechnique")),
        "variables_measured": _names(assets_summary.get("variableMeasured")),
        "data_standards": _names(assets_summary.get("dataStandard")),
        "files": draft["asset_count"],
        "bytes": draft["size"],
        **_describe_assets(assets),
    }
    return summary


def _awards(metadata: dict, /) -> list[dict]:
    """Every award a contributor names, one entry per number, with its NIH project when it is one.

    `nih_serial` is the institute and serial number alone. It stays the same when an award moves to
    a new activity code, as an R61 does to an R33, so it is the steadier of the two to join on.
    """
    awards = []
    for contributor in metadata.get("contributor", []):
        for number in re.split(r"[;,]", contributor.get("awardNumber") or ""):
            number = number.strip()
            if not number:
                continue
            match = NIH_AWARD.search(re.sub(r"\s+", "", number.upper()))
            serial = None if match is None else match["institute"] + match["serial"]
            awards.append(
                {
                    "funder": contributor.get("name"),
                    "number": number,
                    "nih_project": None if match is None or match["activity"] is None else match["activity"] + serial,
                    "nih_serial": serial,
                }
            )
    return awards


def _names(values: list | None, /) -> list[str]:
    """The names in an assets summary list, whose entries are either named objects or plain strings."""
    names = [value["name"] if isinstance(value, dict) else value for value in values or []]
    return names


def _describe_assets(assets: list, /) -> dict:
    """What the draft's asset paths and formats say about its contents, without opening a file.

    Subjects and sessions are the `sub-` and `ses-` entities of the paths, which `dandi organize`
    and BIDS both write. A count is `None` when no path names one, as it means unknown, not zero.
    """
    subjects = set()
    sessions = collections.defaultdict(set)
    formats = collections.Counter()
    nwb_modalities = set()
    bids_datatypes = set()
    for asset in assets:
        path = asset["path"]
        formats[asset.get("encodingFormat", "unknown")] += 1

        subject = SUBJECT.search(path)
        session = SESSION.search(path)
        if subject is not None:
            subjects.add(subject.group(1))
            if session is not None:
                sessions[subject.group(1)].add(session.group(1))

        *folders, file_name = path.split("/")
        bids_datatypes.update(folder for folder in folders if folder in BIDS_DATATYPES)
        stem = file_name.removesuffix(".zarr")
        if stem.endswith(".nwb"):
            suffix = stem.removesuffix(".nwb").rsplit("_", 1)[-1]
            nwb_modalities.update(part for part in suffix.split("+") if part in NWB_MODALITIES)

    counts = sorted(len(labels) for labels in sessions.values())
    median = statistics.median(counts) if counts else None
    description = {
        "encoding_formats": dict(sorted(formats.items())),
        "nwb_modalities": sorted(nwb_modalities),
        "bids_datatypes": sorted(bids_datatypes),
        "subjects": len(subjects) or None,
        "sessions": sum(counts) or None,
        "sessions_per_subject": (
            {"min": counts[0], "median": int(median) if median == int(median) else median, "max": counts[-1]}
            if counts
            else None
        ),
    }
    return description


def _read_ash(github: requests.Session, /) -> dict[str, list[dict]]:
    """Each Dandiset's part in ASH: every project it is incoming or standardized for, and its progress."""
    by_dandiset = collections.defaultdict(list)
    for project in _get_json(github, ASH_PROJECTS_URL)["projects"]:
        key = project["lab"] if "project" not in project else f"{project['lab']}/{project['project']}"
        state = _get_json(github, ASH_STATE_URL.format(name=key.replace("/", "__")), missing_ok=True)
        progress = _progress(state)
        incoming = project["incoming_dandiset_id"]
        standardized = project["standardized_dandiset_id"]
        for role, dandiset_id, counterpart in (
            ("incoming", incoming, standardized),
            ("standardized", standardized, incoming),
        ):
            by_dandiset[dandiset_id].append({"project": key, "role": role, "counterpart": counterpart, **progress})
    dandi_cache.logger.info("Read the ASH state of %d Dandisets.", len(by_dandiset))
    return dict(by_dandiset)


def _progress(state: dict | None, /) -> dict:
    """How far one ASH project's conversion has got, from its manifest in the tracking dataset.

    A project with no manifest yet has not run, and has converted nothing.
    """
    state = state or {}
    converted = state.get("converted_sessions", {})
    kinds = collections.Counter(entry.get("kind") for entry in state.get("unconverted", {}).values())
    progress = {
        "sessions_converted": len(converted),
        "sessions_uploaded": sum(1 for session in converted.values() if session.get("uploaded")),
        # Pending sessions wait on the lab's source data. Failed ones wait on the conversion code.
        "sessions_pending": kinds["pending"],
        "sessions_failed": sum(count for kind, count in kinds.items() if kind != "pending"),
        "upload_pending": state.get("upload_pending", False),
        "last_run": state.get("last_run_at"),
    }
    return progress


def _read_issues(github: requests.Session, /) -> dict[str, list[dict]]:
    """The ASH issues naming each Dandiset in their title or description, open and closed."""
    by_dandiset = collections.defaultdict(list)
    page = 1
    while True:
        params = {"state": "all", "per_page": GITHUB_PAGE_SIZE, "page": page}
        issues = _get_json(github, ASH_ISSUES_URL, params=params)
        for issue in issues:
            if "pull_request" in issue:
                continue
            entry = {
                "number": issue["number"],
                "title": issue["title"],
                "state": issue["state"],
                "url": issue["html_url"],
            }
            for dandiset_id in set(DANDISET_ID.findall(f"{issue['title']}\n{issue.get('body') or ''}")):
                by_dandiset[dandiset_id].append(entry)
        if len(issues) < GITHUB_PAGE_SIZE:
            break
        page += 1
    issues_by_dandiset = {
        dandiset_id: sorted(entries, key=lambda entry: entry["number"]) for dandiset_id, entries in by_dandiset.items()
    }
    return issues_by_dandiset


def _github_session() -> requests.Session:
    """A session that retries GitHub's transient failures and rate limits before giving up."""
    session = requests.Session()
    retries = requests.adapters.Retry(total=5, backoff_factor=2, status_forcelist=(429, 500, 502, 503, 504))
    session.mount("https://", requests.adapters.HTTPAdapter(max_retries=retries))
    session.headers["Accept"] = "application/vnd.github+json"
    return session


def _get_json(
    session: requests.Session, url: str, /, *, params: dict | None = None, missing_ok: bool = False
) -> typing.Any:
    """Read one JSON document, or `None` for a missing one when that is allowed."""
    response = session.get(url, params=params, timeout=60)
    if missing_ok and response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()


if __name__ == "__main__":
    main()
