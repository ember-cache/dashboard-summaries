# /// script
# requires-python = ">=3.13"
# dependencies = ["dandi>=0.74", "numpy", "pynwb", "pyyaml"]
# ///
"""Create a set of example Dandisets on EMBER's sandbox, once, for the dashboard to be built against.

Each example exercises different fields of this cache's summary: NWB and BIDS contents, subjects
and sessions, NWB modalities and BIDS datatypes, awards written in several ways, a Dandiset with no
assets, and an embargoed one that the public summary leaves out. Every file is small and synthetic.

Run it with a sandbox API key from https://dandi.sandbox.emberarchive.org (your account, then
"API Key"):

    EMBER_DANDI_SANDBOX_API_KEY=... uv run sandbox/create_examples.py

It is safe to run again. An example is found by its title among the Dandisets the key's account
owns, its metadata is set again, and files already uploaded are left alone. `--dry-run` builds and
validates the files locally and touches nothing on the sandbox.
"""

import argparse
import dataclasses
import datetime
import json
import pathlib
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
import yaml

INSTANCE = "ember-dandi-sandbox"
TITLE_PREFIX = "Dashboard example"
LICENSE = ["spdx:CC-BY-4.0"]
NIH = {"name": "National Institutes of Health", "identifier": "https://ror.org/01cwqze88"}

#: Real BBQS award numbers, so the BBQS dashboard can test joining the examples to its grants. They
#: are written in the different ways contributors write them on the archive.
AWARDS = {
    "behavior": ["1R34DA059723-01"],
    "ecephys": ["U01DA063534; R61MH135106"],
    "bids": ["R34 DA 059513"],
    "embargoed": ["U01DA063581"],
    "metadata_only": ["R34DA059514, MH138309"],
}

START = datetime.datetime(2026, 3, 2, 9, 30, tzinfo=datetime.UTC)


@dataclasses.dataclass(frozen=True)
class Example:
    """One example Dandiset: its title, what it is for, and how to write its files."""

    slug: str
    title: str
    description: str
    awards: list[str]
    write: typing.Callable[[pathlib.Path], None]
    embargo: bool = False
    funders: list[dict] = dataclasses.field(default_factory=list)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="Build and validate the files, and upload nothing.")
    parser.add_argument(
        "--directory", type=pathlib.Path, help="Where to build the files (a temporary directory by default)."
    )
    arguments = parser.parse_args()

    directory = arguments.directory or pathlib.Path(tempfile.mkdtemp(prefix="dashboard-examples-"))
    client = None if arguments.dry_run else _client()
    owned = {} if client is None else _owned_by_title(client)

    for example in EXAMPLES:
        title = f"{TITLE_PREFIX}: {example.title}"
        example_directory = directory / example.slug
        example_directory.mkdir(parents=True, exist_ok=True)
        example.write(example_directory)

        if client is None:
            identifier = "000000"
        else:
            remote = owned.get(title) or client.create_dandiset(title, {"name": title}, embargo=example.embargo)
            identifier = remote.identifier
            remote.set_raw_metadata({**remote.get_raw_metadata(), **_metadata(example, title=title)})
        # `dandi upload` finds the Dandiset to upload to from this file.
        (example_directory / "dandiset.yaml").write_text(yaml.safe_dump({"identifier": identifier}))
        if client is None:
            _validate(example_directory, example=example)
        files = sorted(
            file.path for file in dandi.files.find_dandi_files(example_directory, dandiset_path=example_directory)
        )
        print(f"{identifier} {title}: {len(files)} files, embargoed {example.embargo}")
        if client is not None and files:
            dandi.upload.upload(
                [example_directory],
                dandi_instance=INSTANCE,
                existing=dandi.upload.UploadExisting.REFRESH,
                validation=dandi.upload.UploadValidation.REQUIRE,
            )


def _client() -> dandi.dandiapi.DandiAPIClient:
    """A client for the sandbox, authenticated from `EMBER_DANDI_SANDBOX_API_KEY`."""
    client = dandi.dandiapi.DandiAPIClient.for_dandi_instance(INSTANCE)
    client.dandi_authenticate()
    return client


def _owned_by_title(client: dandi.dandiapi.DandiAPIClient, /) -> dict:
    """The examples this account already made, by title, so a second run reuses them."""
    params = {"user": "me", "draft": "true", "empty": "true", "embargoed": "true"}
    owned = {
        entry["draft_version"]["name"]: client.get_dandiset(entry["identifier"], "draft")
        for entry in client.paginate("/dandisets/", params=params)
        if entry["draft_version"]["name"].startswith(TITLE_PREFIX)
    }
    return owned


def _metadata(example: Example, /, *, title: str) -> dict:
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
            for number in example.awards
        ],
        *[{**funder, "schemaKey": "Organization", "roleName": ["dcite:Funder"]} for funder in example.funders],
    ]
    metadata = {
        "name": title,
        "description": f"{example.description} Synthetic data, made by the dashboard-summaries example script.",
        "license": LICENSE,
        "contributor": contributors,
        "keywords": ["BBQS", "dashboard example"],
    }
    return metadata


def _validate(directory: pathlib.Path, /, *, example: Example) -> None:
    """Fail on anything that would stop the upload, as `--dry-run` cannot ask the sandbox."""
    command = [str(pathlib.Path(sys.executable).with_name("dandi")), "validate", "--min-severity", "ERROR"]
    result = subprocess.run([*command, str(directory)], capture_output=True, text=True)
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


def _write(nwbfile: pynwb.NWBFile, path: pathlib.Path, /) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with pynwb.NWBHDF5IO(path, mode="w") as io:
        io.write(nwbfile)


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
            _write(nwbfile, directory / f"sub-{subject}" / f"sub-{subject}_ses-{session}_ecephys.nwb")


def _write_bids(directory: pathlib.Path, /) -> None:
    """A BIDS behavior dataset: two mice, each in two social sessions, as tables of scored events."""
    random = numpy.random.default_rng(seed=3)
    description = {"Name": "Dashboard example: dyadic social behavior", "BIDSVersion": "1.10.0", "DatasetType": "raw"}
    (directory / "dataset_description.json").write_text(json.dumps(description, indent=2) + "\n")
    # `dandi upload` needs `dandiset.yaml` at the root, and BIDS has no place for it.
    (directory / ".bidsignore").write_text("dandiset.yaml\n")
    (directory / "README.md").write_text("Synthetic scored social behavior, for the dashboard-summaries examples.\n")
    participants = ["participant_id\tspecies\tsex", "sub-01\tmus musculus\tM", "sub-02\tmus musculus\tF"]
    (directory / "participants.tsv").write_text("\n".join(participants) + "\n")
    for subject in ("01", "02"):
        for session in ("01", "02"):
            beh = directory / f"sub-{subject}" / f"ses-{session}" / "beh"
            beh.mkdir(parents=True, exist_ok=True)
            stem = f"sub-{subject}_ses-{session}_task-social_beh"
            onsets = numpy.sort(random.uniform(0, 600, size=12))
            rows = ["onset\tduration\tbehavior"] + [
                f"{onset:.2f}\t{random.uniform(0.5, 5):.2f}\t{random.choice(['sniff', 'chase', 'groom'])}"
                for onset in onsets
            ]
            (beh / f"{stem}.tsv").write_text("\n".join(rows) + "\n")
            sidecar = {
                "onset": {"Description": "When the behavior began.", "Units": "s"},
                "duration": {"Description": "How long the behavior lasted.", "Units": "s"},
                "behavior": {"Description": "The scored behavior."},
            }
            (beh / f"{stem}.json").write_text(json.dumps(sidecar, indent=2) + "\n")


def _write_embargoed(directory: pathlib.Path, /) -> None:
    """One recording, in a Dandiset an anonymous reader cannot open."""
    start = START
    nwbfile = _nwbfile(
        subject="mouse1",
        session="embargoed",
        start=start,
        species="Mus musculus",
        description="A synthetic session under embargo.",
    )
    _write(nwbfile, directory / "sub-mouse1" / "sub-mouse1_ses-embargoed.nwb")


def _write_nothing(directory: pathlib.Path, /) -> None:
    """A Dandiset with metadata and no assets, as a newly created one is."""


EXAMPLES = [
    Example(
        slug="behavior",
        title="open-field behavior",
        description="Open-field behavior of three mice over four sessions each, stored as NWB.",
        awards=AWARDS["behavior"],
        write=_write_behavior,
    ),
    Example(
        slug="ecephys",
        title="chronic hippocampal recordings",
        description="Chronic recordings from two rats over three weeks, stored as NWB.",
        awards=AWARDS["ecephys"],
        funders=[{"name": "Example Foundation", "awardNumber": "EF-2026-17"}],
        write=_write_ecephys,
    ),
    Example(
        slug="bids",
        title="dyadic social behavior",
        description="Scored social behavior of two mice over two sessions each, stored as BIDS.",
        awards=AWARDS["bids"],
        write=_write_bids,
    ),
    Example(
        slug="embargoed",
        title="embargoed recording",
        description="One recording under embargo, which the public summary leaves out.",
        awards=AWARDS["embargoed"],
        write=_write_embargoed,
        embargo=True,
    ),
    Example(
        slug="metadata_only",
        title="metadata only",
        description="A Dandiset with no assets yet, with award numbers written in several ways.",
        awards=AWARDS["metadata_only"],
        write=_write_nothing,
    ),
]


if __name__ == "__main__":
    main()
