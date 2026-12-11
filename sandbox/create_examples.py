# /// script
# requires-python = ">=3.13"
# dependencies = ["dandi>=0.74", "numpy", "pynwb"]
# ///
"""Create a set of example Dandisets on EMBER's sandbox, once, for the dashboard to be built against.

They follow the kinds of Dandiset BBQS keeps on EMBER.

- A publication-ready dataset is NWB or BIDS with full metadata, as a lab would publish it. One of
  them is published.
- ASH's working Dandisets come in pairs. `Incoming: <PI> <award>` holds a lab's raw uploads under
  `sourcedata/raw/`, one folder per session, as the lab sent them. `Standardized: <PI> <award>`
  holds what ASH converted them into, NWB or a BIDS study. A lab can have an incoming Dandiset
  before it has a standardized one.

Each title ends in `(Dashboard Example #NN)`, and every file is small and synthetic.

Run it with a sandbox API key from https://dandi.sandbox.emberarchive.org (your account, then
"API Key"):

    EMBER_DANDI_SANDBOX_API_KEY=... uv run sandbox/create_examples.py

It is safe to run again. An example is found by the number its title ends in, among the Dandisets
the key's account owns, its metadata is set again, files already uploaded are left alone, and one
already published is not published again. `--dry-run` builds and validates the files locally and
touches nothing on the sandbox.
"""

import argparse
import dataclasses
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import typing
import uuid

import dandi.dandiapi
import dandi.files
import dandi.upload
import numpy
import pynwb
import pynwb.behavior
import pynwb.ecephys
import pynwb.file

INSTANCE = "ember-dandi-sandbox"
LICENSE = ["spdx:CC-BY-4.0"]
NIH = {"name": "National Institutes of Health", "identifier": "https://ror.org/01cwqze88"}

#: How every example's title ends. A second run finds the examples it already made by this number.
SUFFIX = re.compile(r"\(Dashboard Example #(\d+)\)$")

#: Invented award numbers, by example, written in the different ways contributors write them on the
#: archive. They use real NIH institute codes, so the cache reads them as NIH awards, and serials far
#: above any NIH has issued, so none can be mistaken for a real grant.
AWARDS = {
    1: ["1R34DA990001-01"],
    2: ["U01DA990002; R61MH990003"],
    3: ["R34 DA 990004"],
    4: ["U01DA990005"],
    5: ["R34DA990006, MH990007"],
    6: ["R34DA990008"],
    7: ["R34DA990008"],
    8: ["R61MH990009"],
    9: ["R61MH990009"],
    10: ["R61MH990010"],
}

START = datetime.datetime(2026, 3, 2, 9, 30, tzinfo=datetime.UTC)

#: The sessions an incoming Dandiset receives and its standardized one converts: `(day, animal)`.
EPHYS_SESSIONS = [(0, "m01"), (3, "m01"), (0, "m02"), (3, "m02")]
SOCIAL_SESSIONS = [(0, "pair1"), (7, "pair1"), (14, "pair1")]


@dataclasses.dataclass(frozen=True)
class Example:
    """One example Dandiset: its title, what it is for, and how to write its files."""

    number: int
    name: str
    description: str
    write: typing.Callable[[pathlib.Path], None]
    embargo: bool = False
    #: An incoming Dandiset holds a lab's files as they came, which are neither NWB nor BIDS.
    allow_any_path: bool = False
    publish: bool = False
    funders: list[dict] = dataclasses.field(default_factory=list)

    @property
    def title(self) -> str:
        return f"{self.name} (Dashboard Example #{self.number:02d})"

    @property
    def slug(self) -> str:
        return f"example-{self.number:02d}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="Build and validate the files, and upload nothing.")
    parser.add_argument(
        "--directory", type=pathlib.Path, help="Where to build the files (a temporary directory by default)."
    )
    arguments = parser.parse_args()

    directory = arguments.directory or pathlib.Path(tempfile.mkdtemp(prefix="dashboard-examples-"))
    client = None if arguments.dry_run else _client()
    owned = {} if client is None else _owned_by_number(client)

    for example in EXAMPLES:
        example_directory = directory / example.slug
        example_directory.mkdir(parents=True, exist_ok=True)
        example.write(example_directory)

        remote = None
        identifier = "000000"
        if client is not None:
            remote = owned.get(example.number) or client.create_dandiset(
                example.title, {"name": example.title}, embargo=example.embargo
            )
            identifier = remote.identifier
            remote.set_raw_metadata({**remote.get_raw_metadata(), **_metadata(example)})
        # `dandi upload` finds the Dandiset to upload to from this file, and validates it as its metadata.
        # JSON, which is YAML too, because it quotes the identifier: PyYAML leaves `000369` bare, as it
        # cannot be octal, and the YAML 1.2 reader in `dandi` then reads it as the number 369.
        dandiset_yaml = {"identifier": identifier, **_metadata(example)}
        (example_directory / "dandiset.yaml").write_text(json.dumps(dandiset_yaml, indent=2) + "\n")
        if remote is None:
            _validate(example_directory, example=example)

        files = sorted(
            file.path
            for file in dandi.files.find_dandi_files(
                example_directory, dandiset_path=example_directory, allow_all=example.allow_any_path
            )
            if isinstance(file, dandi.files.LocalAsset)
        )
        print(f"{identifier} {example.title}: {len(files)} files, embargoed {example.embargo}")
        if remote is not None and files:
            dandi.upload.upload(
                [example_directory],
                dandi_instance=INSTANCE,
                # Regenerated NWB files always differ in their creation times, so only new paths upload.
                existing=dandi.upload.UploadExisting.SKIP,
                validation=dandi.upload.UploadValidation.REQUIRE,
                allow_any_path=example.allow_any_path,
            )
        if remote is not None and example.publish:
            _publish(remote)


def _client() -> dandi.dandiapi.DandiAPIClient:
    """A client for the sandbox, authenticated from `EMBER_DANDI_SANDBOX_API_KEY`."""
    client = dandi.dandiapi.DandiAPIClient.for_dandi_instance(INSTANCE)
    client.dandi_authenticate()
    return client


def _owned_by_number(client: dandi.dandiapi.DandiAPIClient, /) -> dict:
    """The examples this account already made, by number, so a second run reuses them."""
    params = {"user": "me", "draft": "true", "empty": "true", "embargoed": "true"}
    owned = {}
    for entry in client.paginate("/dandisets/", params=params):
        match = SUFFIX.search(entry["draft_version"]["name"])
        if match is not None:
            owned[int(match.group(1))] = client.get_dandiset(entry["identifier"], "draft")
    return owned


def _publish(remote: dandi.dandiapi.RemoteDandiset, /) -> None:
    """Publish the draft once, after the archive has validated what was just uploaded."""
    dandiset = remote.client.get(f"/dandisets/{remote.identifier}/")
    if dandiset["most_recent_published_version"] is not None:
        print(f"{remote.identifier} is already published as {dandiset['most_recent_published_version']['version']}")
        return
    remote.wait_until_valid(max_time=600)
    published = remote.publish(max_time=600)
    print(f"{remote.identifier} published as {published.version_id}")


def _metadata(example: Example, /) -> dict:
    """The Dandiset metadata of one example: fictional people, and real award numbers."""
    contributors = [
        {
            "schemaKey": "Person",
            "name": "Example, Alex",
            "email": "alex.example@example.org",
            "roleName": ["dcite:ContactPerson", "dcite:DataCurator"],
            "includeInCitation": True,
        },
        {
            "schemaKey": "Person",
            "name": "Sample, Robin",
            "roleName": ["dcite:ProjectLeader", "dcite:Researcher"],
            "includeInCitation": True,
        },
        *[
            {**NIH, "schemaKey": "Organization", "roleName": ["dcite:Funder"], "awardNumber": number}
            for number in AWARDS[example.number]
        ],
        *[{**funder, "schemaKey": "Organization", "roleName": ["dcite:Funder"]} for funder in example.funders],
    ]
    metadata = {
        "name": example.title,
        "description": f"{example.description} Synthetic data, made by the dashboard-summaries example script.",
        "license": LICENSE,
        "contributor": contributors,
        "keywords": ["BBQS", "dashboard example"],
    }
    return metadata


def _validate(directory: pathlib.Path, /, *, example: Example) -> None:
    """Fail on anything that would stop the upload, as `--dry-run` cannot ask the sandbox."""
    command = [str(pathlib.Path(sys.executable).with_name("dandi")), "validate", "--min-severity", "ERROR"]
    environment = dict(os.environ)
    if example.allow_any_path:
        # A developer option of `dandi validate`, which `dandi upload` offers without one.
        command.append("--allow-any-path")
        environment["DANDI_DEVEL"] = "1"
    result = subprocess.run([*command, str(directory)], capture_output=True, text=True, env=environment)
    if result.returncode != 0:
        raise RuntimeError(f"{example.slug} would not pass upload validation:\n{result.stdout}{result.stderr}")


def _nwbfile(*, subject: str, session: str, start: datetime.datetime, species: str, description: str) -> pynwb.NWBFile:
    nwbfile = pynwb.NWBFile(
        session_description=description,
        identifier=str(uuid.uuid4()),
        session_start_time=start,
        session_id=session,
        lab="Example lab",
        institution="Example University",
        experimenter=["Example, Alex"],
    )
    nwbfile.subject = pynwb.file.Subject(
        subject_id=subject,
        species=species,
        sex="F" if subject.endswith(("2", "4")) else "M",
        age="P90D",
        description="A synthetic subject.",
    )
    return nwbfile


def _add_position(nwbfile: pynwb.NWBFile, /, *, random: numpy.random.Generator) -> None:
    timestamps = numpy.arange(0, 60, 0.1)
    position = pynwb.behavior.Position(name="Position")
    position.create_spatial_series(
        name="SpatialSeries",
        data=numpy.cumsum(random.normal(scale=0.01, size=(timestamps.size, 2)), axis=0),
        timestamps=timestamps,
        reference_frame="The center of the arena.",
    )
    module = nwbfile.create_processing_module(name="behavior", description="Tracked position.")
    module.add(position)


def _add_ephys(nwbfile: pynwb.NWBFile, /, *, random: numpy.random.Generator) -> None:
    device = nwbfile.create_device(name="Probe", description="A synthetic four-channel probe.")
    group = nwbfile.create_electrode_group(
        name="shank0", description="The probe's one shank.", location="CA1", device=device
    )
    for _ in range(4):
        nwbfile.add_electrode(group=group, location="CA1")
    electrodes = nwbfile.create_electrode_table_region(region=list(range(4)), description="Every channel.")
    nwbfile.add_acquisition(
        pynwb.ecephys.ElectricalSeries(
            name="ElectricalSeries",
            data=random.integers(-500, 500, size=(3000, 4), dtype=numpy.int16),
            electrodes=electrodes,
            rate=1000.0,
            conversion=1e-6,
        )
    )


def _write(nwbfile: pynwb.NWBFile, path: pathlib.Path, /) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with pynwb.NWBHDF5IO(path, mode="w") as io:
        io.write(nwbfile)


def _write_text(path: pathlib.Path, text: str, /) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _write_bids_events(
    directory: pathlib.Path, /, *, subject: str, session: str, task: str, kind: str = "events", random
) -> None:
    """One session's scored behavior as a BIDS `beh` table and its sidecar."""
    stem = f"sub-{subject}_ses-{session}_task-{task}_{kind}"
    onsets = numpy.sort(random.uniform(0, 600, size=12))
    rows = ["onset\tduration\tbehavior"] + [
        f"{onset:.2f}\t{random.uniform(0.5, 5):.2f}\t{random.choice(['sniff', 'chase', 'groom'])}" for onset in onsets
    ]
    beh = directory / f"sub-{subject}" / f"ses-{session}" / "beh"
    _write_text(beh / f"{stem}.tsv", "\n".join(rows) + "\n")
    sidecar = {
        "onset": {"Description": "When the behavior began.", "Units": "s"},
        "duration": {"Description": "How long the behavior lasted.", "Units": "s"},
        "behavior": {"Description": "The scored behavior."},
    }
    _write_text(beh / f"{stem}.json", json.dumps(sidecar, indent=2) + "\n")


def _write_bids_root(directory: pathlib.Path, /, *, name: str, dataset_type: str, award: str) -> None:
    description = {
        "Name": name,
        "BIDSVersion": "1.10.0",
        "DatasetType": dataset_type,
        "Authors": ["Alex Example", "Robin Sample"],
        "Funding": [award],
    }
    _write_text(directory / "dataset_description.json", json.dumps(description, indent=2) + "\n")
    _write_text(directory / "README.md", f"{name}. Synthetic, for the dashboard-summaries examples.\n")


def _write_behavior(directory: pathlib.Path, /) -> None:
    """Three mice, four open-field sessions each, with a tracked position."""
    random = numpy.random.default_rng(seed=1)
    for subject_index in range(1, 4):
        subject = f"mouse{subject_index}"
        for session_index in range(1, 5):
            start = START + datetime.timedelta(days=session_index, hours=subject_index)
            session = start.strftime("%Y%m%dT%H%M%S")
            nwbfile = _nwbfile(
                subject=subject,
                session=session,
                start=start,
                species="Mus musculus",
                description="A synthetic open-field session.",
            )
            _add_position(nwbfile, random=random)
            _write(nwbfile, directory / f"sub-{subject}" / f"sub-{subject}_ses-{session}_behavior.nwb")


def _write_ecephys(directory: pathlib.Path, /) -> None:
    """Two rats, six recordings each across three weeks, from a four-channel probe in CA1."""
    random = numpy.random.default_rng(seed=2)
    for subject_index in range(1, 3):
        subject = f"rat{subject_index}"
        for session_index in range(6):
            start = START + datetime.timedelta(days=3 * session_index, hours=subject_index)
            session = start.strftime("%Y%m%dT%H%M%S")
            nwbfile = _nwbfile(
                subject=subject,
                session=session,
                start=start,
                species="Rattus norvegicus",
                description="A synthetic chronic recording.",
            )
            _add_ephys(nwbfile, random=random)
            _write(nwbfile, directory / f"sub-{subject}" / f"sub-{subject}_ses-{session}_ecephys.nwb")


def _write_bids(directory: pathlib.Path, /) -> None:
    """A BIDS behavior dataset: two mice, each in two social sessions, as tables of scored events."""
    random = numpy.random.default_rng(seed=3)
    description = {"Name": "Dashboard example: dyadic social behavior", "BIDSVersion": "1.10.0", "DatasetType": "raw"}
    _write_text(directory / "dataset_description.json", json.dumps(description, indent=2) + "\n")
    # `dandi upload` needs `dandiset.yaml` at the root, and BIDS has no place for it.
    _write_text(directory / ".bidsignore", "dandiset.yaml\n")
    _write_text(directory / "README.md", "Synthetic scored social behavior, for the dashboard-summaries examples.\n")
    participants = ["participant_id\tspecies\tsex", "sub-01\tmus musculus\tM", "sub-02\tmus musculus\tF"]
    _write_text(directory / "participants.tsv", "\n".join(participants) + "\n")
    for subject in ("01", "02"):
        for session in ("01", "02"):
            _write_bids_events(directory, subject=subject, session=session, task="social", kind="beh", random=random)


def _write_embargoed(directory: pathlib.Path, /) -> None:
    """One recording, in a Dandiset an anonymous reader cannot open."""
    nwbfile = _nwbfile(
        subject="mouse1",
        session="embargoed",
        start=START,
        species="Mus musculus",
        description="A synthetic session under embargo.",
    )
    _write(nwbfile, directory / "sub-mouse1" / "sub-mouse1_ses-embargoed.nwb")


def _write_nothing(directory: pathlib.Path, /) -> None:
    """A Dandiset with metadata and no assets, as a newly created one is."""


def _write_incoming_ephys(directory: pathlib.Path, /) -> None:
    """A lab's raw uploads: one folder per session of raw ephys samples and tracked positions."""
    random = numpy.random.default_rng(seed=6)
    raw = directory / "sourcedata" / "raw"
    _write_text(
        raw / "animals.csv",
        "animal,species,sex,date_of_birth\nm01,Mus musculus,M,2025-12-01\nm02,Mus musculus,F,2025-12-01\n",
    )
    for day, animal in EPHYS_SESSIONS:
        session = raw / f"{(START + datetime.timedelta(days=day)):%Y-%m-%d}_{animal}"
        session.mkdir(parents=True, exist_ok=True)
        (session / "recording.bin").write_bytes(random.integers(-500, 500, size=(3000, 4), dtype=numpy.int16).tobytes())
        header = {"animal": animal, "sampling_rate_hz": 1000, "channels": 4, "dtype": "int16", "region": "CA1"}
        _write_text(session / "recording.json", json.dumps(header, indent=2) + "\n")
        rows = ["time_s,x_m,y_m"] + [
            f"{t / 10:.1f},{x:.4f},{y:.4f}" for t, (x, y) in enumerate(random.normal(size=(600, 2)))
        ]
        _write_text(session / "tracking.csv", "\n".join(rows) + "\n")


def _write_standardized_ephys(directory: pathlib.Path, /) -> None:
    """ASH's NWB conversion of the incoming sessions, with the last still waiting to be converted."""
    random = numpy.random.default_rng(seed=7)
    for day, animal in EPHYS_SESSIONS[:-1]:
        start = START + datetime.timedelta(days=day)
        session = start.strftime("%Y%m%d")
        nwbfile = _nwbfile(
            subject=animal, session=session, start=start, species="Mus musculus", description="A converted session."
        )
        _add_ephys(nwbfile, random=random)
        _add_position(nwbfile, random=random)
        _write(nwbfile, directory / f"sub-{animal}" / f"sub-{animal}_ses-{session}_ecephys+behavior.nwb")


def _write_incoming_social(directory: pathlib.Path, /) -> None:
    """A lab's raw uploads: one folder per session of hand-scored social behavior."""
    random = numpy.random.default_rng(seed=8)
    raw = directory / "sourcedata" / "raw"
    _write_text(raw / "subjects.csv", "pair,animal,species,sex\npair1,a,Mus musculus,M\npair1,b,Mus musculus,F\n")
    for day, pair in SOCIAL_SESSIONS:
        session = raw / f"{(START + datetime.timedelta(days=day)):%Y%m%d}_{pair}"
        rows = ["start_s,end_s,actor,behavior"] + [
            f"{onset:.2f},{onset + random.uniform(0.5, 5):.2f},{random.choice(['a', 'b'])},"
            f"{random.choice(['sniff', 'chase', 'groom'])}"
            for onset in numpy.sort(random.uniform(0, 600, size=12))
        ]
        _write_text(session / "scores.csv", "\n".join(rows) + "\n")
        _write_text(session / "session.json", json.dumps({"pair": pair, "arena": "home cage", "scorer": "AE"}) + "\n")


def _write_standardized_social(directory: pathlib.Path, /) -> None:
    """ASH's BIDS study of the incoming sessions: a raw BIDS dataset under `sourcedata/rawbids/`."""
    random = numpy.random.default_rng(seed=9)
    _write_bids_root(directory, name="Standardized social behavior", dataset_type="study", award="R61MH990009")
    _write_text(directory / ".bidsignore", "dandiset.yaml\n")
    rawbids = directory / "sourcedata" / "rawbids"
    _write_bids_root(rawbids, name="Standardized social behavior", dataset_type="raw", award="R61MH990009")
    _write_text(
        rawbids / "participants.tsv", "participant_id\tspecies\tsex\nsub-a\tmus musculus\tM\nsub-b\tmus musculus\tF\n"
    )
    for day, _ in SOCIAL_SESSIONS:
        session = f"{(START + datetime.timedelta(days=day)):%Y%m%d}"
        for subject in ("a", "b"):
            _write_bids_events(rawbids, subject=subject, session=session, task="social", random=random)


def _write_incoming_pending(directory: pathlib.Path, /) -> None:
    """A lab's first raw uploads, before ASH has a conversion for them."""
    raw = directory / "sourcedata" / "raw"
    for day in (0, 1):
        session = raw / f"session-{(START + datetime.timedelta(days=day)):%Y%m%d}"
        _write_text(session / "notes.txt", "Two animals in the arena for ten minutes, video on cameras 1 and 2.\n")
        _write_text(session / "cameras.json", json.dumps({"cameras": [1, 2], "fps": 30}) + "\n")


EXAMPLES = [
    Example(
        number=1,
        name="Open-field behavior",
        description="Open-field behavior of three mice over four sessions each, stored as NWB, ready to publish.",
        write=_write_behavior,
        publish=True,
    ),
    Example(
        number=2,
        name="Chronic hippocampal recordings",
        description="Chronic recordings from two rats over three weeks, stored as NWB, ready to publish.",
        funders=[{"name": "Example Foundation", "awardNumber": "EF-2026-17"}],
        write=_write_ecephys,
    ),
    Example(
        number=3,
        name="Dyadic social behavior",
        description="Scored social behavior of two mice over two sessions each, stored as BIDS, ready to publish.",
        write=_write_bids,
    ),
    Example(
        number=4,
        name="Embargoed recording",
        description="One recording under embargo, which the public summary leaves out.",
        write=_write_embargoed,
        embargo=True,
    ),
    Example(
        number=5,
        name="Metadata only",
        description="A Dandiset with no assets yet, with award numbers written in several ways.",
        write=_write_nothing,
    ),
    Example(
        number=6,
        name="Incoming: Example R34DA990008",
        description="Raw ephys and tracking as the lab uploaded them, one folder per session, before standardization.",
        write=_write_incoming_ephys,
        allow_any_path=True,
    ),
    Example(
        number=7,
        name="Standardized: Example R34DA990008",
        description="The NWB conversion of Dashboard Example #06, with one session still to convert.",
        write=_write_standardized_ephys,
    ),
    Example(
        number=8,
        name="Incoming: Sample R61MH990009",
        description=(
            "Hand-scored social behavior as the lab uploaded it, one folder per session, before standardization."
        ),
        write=_write_incoming_social,
        allow_any_path=True,
    ),
    Example(
        number=9,
        name="Standardized: Sample R61MH990009",
        description="The BIDS study converted from Dashboard Example #08, with its raw BIDS under sourcedata/rawbids.",
        write=_write_standardized_social,
    ),
    Example(
        number=10,
        name="Incoming: Sample R61MH990010",
        description="A lab's first raw uploads, which have no standardized Dandiset yet.",
        write=_write_incoming_pending,
        allow_any_path=True,
    ),
]


if __name__ == "__main__":
    main()
