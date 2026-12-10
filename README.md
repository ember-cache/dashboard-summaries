# EMBER Cache: `dashboard-summaries`

A summary of every Dandiset on the [EMBER archive](https://emberarchive.org), one record per Dandiset, for the [BBQS](https://brain-bbqs.org) dashboards.

For now it reads [EMBER's sandbox](https://dandi.sandbox.emberarchive.org), so the dashboard can be built against test data first.
[`sandbox/`](sandbox/) has a script that fills the sandbox with example Dandisets for that.
It moves to production EMBER later, as [#2](https://github.com/ember-cache/dashboard-summaries/issues/2) describes.

Each record says what the Dandiset is, what it holds and how far its standardization has got.
It joins three public sources.

- **EMBER's API** says which Dandisets are live and open, and gives each draft's validation status, asset count, size and last change.
- **EMBER's bucket** holds each open Dandiset's draft metadata (title, contributors, awards, species, approaches) and its asset manifest.
  The asset paths give the subjects, the sessions per subject, the NWB modalities and the BIDS datatypes, without opening any file.
- **[ASH](https://github.com/brain-bbqs/bbqs-ash)**, the BBQS Automated Standardization Helper, converts each lab's raw uploads (its *incoming* Dandiset) into NWB or BIDS (its *standardized* Dandiset).
  Its project registry, the per-project conversion state kept in its [tracking dataset](https://github.com/brain-bbqs/data-ingest-runner-tracking), and its issues, which are where standardized output is reviewed, give each Dandiset's ingest status.
  ASH converts into production EMBER, so its status is joined only there.
  On the sandbox, whose Dandisets reuse the same IDs, `ash` and `issues` are always empty.

Only what an anonymous reader can already see is published.
An open Dandiset has a full record.
An embargoed one appears only when ASH names it, and then with nothing but its ASH status and issues.
Dandisets that are deleted, or embargoed and unknown to ASH, do not appear.

Updated daily.

A second output, `dashboard_summaries_checked_at`, records the UTC date each Dandiset was last read.
It is bookkeeping rather than data.
It lets a run that cannot reach every Dandiset read the ones it has gone longest without, and at the archive's present size every run reads them all.



## Fields

The key is the six-digit Dandiset ID.
Dates are as the archive gives them, in UTC.

| Field | Meaning |
|---|---|
| `access` | `open`, or `embargoed` for a Dandiset an anonymous reader cannot open. An embargoed record has only `access`, `ash` and `issues`. |
| `name` | The draft's title. |
| `url` | The draft's page on the archive. |
| `status` | The draft's validation status on the archive, such as `Valid`, `Invalid` or `Published`. |
| `created` | When the Dandiset was created. |
| `modified` | When the draft last changed, its metadata or its assets. |
| `latest_published_version` | The most recent published version, or `null` if there is none. |
| `contributors` | Every person the metadata names, with their DANDI roles, such as `dcite:ContactPerson`. |
| `awards` | One entry per award number a contributor gives: its `funder`, the `number` as entered, and for NIH awards the `nih_project` (activity code, institute and serial, such as `R34DA059723`) and the `nih_serial` (institute and serial alone, such as `DA059723`). `nih_project` is `null` when the number omits the activity code. `nih_serial` survives a change of activity code, such as R61 to R33, so it is the steadier key to join on. |
| `species`, `approaches`, `measurement_techniques`, `variables_measured`, `data_standards` | The archive's own summary of the draft's assets. |
| `files`, `bytes` | The draft's asset count and total size. |
| `encoding_formats` | How many assets have each media type, such as `application/x-nwb` or `video/mp4`. |
| `nwb_modalities` | The modalities NWB file names carry, as `dandi organize` writes them (`ecephys`, `behavior`, `image` and so on). |
| `bids_datatypes` | The BIDS datatype folders the asset paths use (`beh`, `ieeg`, `micr` and so on). |
| `subjects` | How many distinct subjects (`sub-` entities) the asset paths name, or `null` if none does. |
| `sessions` | How many distinct sessions (`ses-` entities within a subject) the asset paths name, or `null` if none does. |
| `sessions_per_subject` | The `min`, `median` and `max` sessions per subject, over the subjects with sessions, or `null`. |
| `ash` | One entry per ASH project the Dandiset belongs to: the `project`, its `role` (`incoming` or `standardized`), the `counterpart` Dandiset on the other side, and the project's progress (`sessions_converted`, `sessions_uploaded`, `sessions_pending` waiting on the lab's source data, `sessions_failed` waiting on the conversion code, `upload_pending`, and `last_run`). Empty for a Dandiset ASH does not handle. |
| `issues` | The ASH issues, open and closed, whose title or description names the Dandiset, with their `number`, `title`, `state` and `url`. |

These two records are from a run against production EMBER.
An open Dandiset looks like this.

```json
{"000463": {"access": "open", "name": "Mouse food sniff", "url": "https://dandi.emberarchive.org/dandiset/000463/draft", "status": "Valid", "created": "2025-09-11T19:50:38.044954Z", "modified": "2026-04-30T20:30:16.262319Z", "latest_published_version": null, "contributors": [{"name": "Gao, Mang", "roles": ["dcite:ContactPerson"]}], "awards": [{"funder": "National Institutes of Health", "number": "R34DA059723", "nih_project": "R34DA059723", "nih_serial": "DA059723"}, {"funder": "National Institutes of Health", "number": "R37NS061963", "nih_project": "R37NS061963", "nih_serial": "NS061963"}], "species": ["Mus musculus - House mouse"], "approaches": [], "measurement_techniques": ["analytical technique"], "variables_measured": ["ProcessingModule"], "data_standards": ["Neurodata Without Borders (NWB)"], "files": 3372, "bytes": 3259685026682, "encoding_formats": {"application/x-nwb": 533, "video/avi": 2839}, "nwb_modalities": ["image"], "bids_datatypes": [], "subjects": 51, "sessions": 533, "sessions_per_subject": {"min": 2, "median": 7, "max": 38}, "ash": [], "issues": [{"number": 22, "title": "Packaging review for 000463 (Mouse food sniff - Mang Gao)", "state": "open", "url": "https://github.com/brain-bbqs/bbqs-ash/issues/22"}]}}
```

An embargoed one that ASH handles looks like this.

```json
{"000601": {"access": "embargoed", "ash": [{"project": "sanes/big-arena-2024-12", "role": "incoming", "counterpart": "000629", "sessions_converted": 0, "sessions_uploaded": 0, "sessions_pending": 11, "sessions_failed": 0, "upload_pending": false, "last_run": null}], "issues": [{"number": 60, "title": "Sanes BIG_ARENA source data disagrees with sync.csv in 13 sessions", "state": "open", "url": "https://github.com/brain-bbqs/bbqs-ash/issues/60"}]}}
```

Awards are listed per Dandiset rather than rolled up per award, because an embargoed Dandiset's awards are not public.
To summarize by award, group the open records on `nih_serial` and join the embargoed ones through the grant links the dashboard already keeps.



## One-time use

If you only plan to use this cache infrequently or from disparate locations, you can directly download the latest version of the cache as a compressed [JSON Lines](https://jsonlines.org/) file from the `dist` branch.
Each line is a single-key object, `{"<key>": <value>}`, and each key appears once.

### Python API (recommended)

```python
import gzip
import json
import urllib.request

url = "https://raw.githubusercontent.com/ember-cache/dashboard-summaries/refs/heads/dist/derivatives/dashboard_summaries.jsonl.gz"
with urllib.request.urlopen(url) as response:
    lines = gzip.decompress(response.read()).decode("utf-8").splitlines()
dashboard_summaries = {key: value for line in lines if line for key, value in json.loads(line).items()}
```

### Save to file

```bash
curl https://raw.githubusercontent.com/ember-cache/dashboard-summaries/refs/heads/dist/derivatives/dashboard_summaries.jsonl.gz -o dashboard_summaries.jsonl.gz
```

### Outputs past 50 MiB

An output whose compressed file would pass 50 MiB, GitHub's warning size for one file, is published instead as a [Zarr](https://zarr.dev/) store, `derivatives/dashboard_summaries.zarr/`.
Its chunk files are gzip-compressed pieces of the same JSON Lines, each holding whole lines, so list them and read them in order.
[`valid-nwb-file-to-array-sizes`](https://github.com/dandi-cache/valid-nwb-file-to-array-sizes) is a cache published this way.

```python
import gzip, json, urllib.request

chunks = "https://api.github.com/repos/ember-cache/dashboard-summaries/contents/derivatives/dashboard_summaries.zarr/stream/c?ref=dist"
files = sorted((entry["download_url"] for entry in json.load(urllib.request.urlopen(chunks))), key=lambda url: int(url.rsplit("/", 1)[1]))
dashboard_summaries = {key: value for url in files for line in gzip.decompress(urllib.request.urlopen(url).read()).decode().splitlines() if line for key, value in json.loads(line).items()}
```

Any Zarr library can also open the store over HTTP and fetch only the chunks it needs.

```python
import zarr  # pip install "zarr>=3" fsspec aiohttp

url = "https://raw.githubusercontent.com/ember-cache/dashboard-summaries/refs/heads/dist/derivatives/dashboard_summaries.zarr"
stream = zarr.open_group(url, mode="r")["stream"]
first_chunk = stream[: stream.chunks[0]].tobytes().decode("utf-8")
```



## Repeated use

If you plan on using this cache regularly, clone the `derivatives` branch of this repository:

```bash
git clone --branch derivatives https://github.com/ember-cache/dashboard-summaries.git
```

Or, if you prefer [DataLad](https://www.datalad.org/):

```bash
datalad clone https://github.com/ember-cache/dashboard-summaries.git --branch derivatives
```

The `derivatives` branch also keeps the log of every update under `logs/`, next to the results it produced.

Then set up a CRON on your system to pull the latest version of the cache at your desired frequency.

For example, through `crontab -e`, add:

```bash
0 0 * * * git -C /path/to/dashboard-summaries pull
```

This will minimize data overhead by only loading the most recent changes.

Each output is a store on the `derivatives` branch, where it is the whole log, uncompacted, and plain text:

```python
import json, pathlib

chunks = sorted(pathlib.Path("dashboard-summaries/derivatives/dashboard_summaries.zarr/stream/c").iterdir(), key=lambda path: int(path.name))
dashboard_summaries = {key: value for chunk in chunks for line in chunk.read_text().splitlines() if line for key, value in json.loads(line).items()}
```


## Reading the `derivatives` branch

Each output is kept on the `derivatives` branch as a [Zarr](https://zarr.dev/) v3 store of JSON Lines: a one-dimensional `uint8` array whose bytes are the lines, padded with newlines to the end of its last chunk.
A key recorded more than once keeps its last line, which the dictionary below does by itself.

```python
import json

import zarr  # zarr>=3, with fsspec and aiohttp to read over HTTP

url = "https://raw.githubusercontent.com/ember-cache/dashboard-summaries/derivatives/derivatives/dashboard_summaries.zarr"
stream = zarr.open_group(url, mode="r")["stream"]
lines = stream[:].tobytes().decode("utf-8").splitlines()
dashboard_summaries = {key: value for line in lines if line for key, value in json.loads(line).items()}
```

Without Zarr, each chunk is a plain file of whole lines at `derivatives/dashboard_summaries.zarr/stream/c/<n>`, read in order of `n`.
