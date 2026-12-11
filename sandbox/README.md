# Example Dandisets on EMBER's sandbox

`create_examples.py` makes a set of example Dandisets on [EMBER's sandbox](https://dandi.sandbox.emberarchive.org), once.
They give the BBQS dashboard something to be built against while this cache reads the sandbox (see [#2](https://github.com/ember-cache/dashboard-summaries/issues/2)).
Every title ends in `(Dashboard Example #NN)`, every file is small and synthetic, and every person is fictional.

They follow the kinds of Dandiset BBQS keeps on EMBER.

- **Publication-ready datasets** (#01 to #05) are NWB or BIDS with full metadata, as a lab would publish them.
  #01 is published on the sandbox.
- **ASH's working Dandisets** (#06 to #10) mirror how [ASH](https://github.com/brain-bbqs/bbqs-ash) names and lays them out.
  `Incoming: <PI> <award>` holds a lab's raw uploads under `sourcedata/raw/`, one folder per session.
  `Standardized: <PI> <award>` holds what ASH converted them into.

| # | Title | What it exercises |
|---|---|---|
| 01 | Open-field behavior | NWB with the `behavior` modality, three subjects with four sessions each, an award written as `1R34DA990001-01`, and a published version |
| 02 | Chronic hippocampal recordings | NWB with the `ecephys` modality, two subjects with six sessions each over three weeks, two awards in one field (`U01DA990002; R61MH990003`) and a non-NIH funder |
| 03 | Dyadic social behavior | BIDS with the `beh` datatype, two subjects with two sessions each, an award written with spaces (`R34 DA 990004`) |
| 04 | Embargoed recording | An embargoed Dandiset, which the public summary leaves out |
| 05 | Metadata only | A Dandiset with no assets, and an award with no activity code (`MH990007`) |
| 06 | Incoming: Example R34DA990008 | Raw ephys and tracking files in four session folders, with no subjects or sessions the cache can read from the paths |
| 07 | Standardized: Example R34DA990008 | The NWB conversion of #06 (`ecephys+behavior`), with three of its four sessions converted |
| 08 | Incoming: Sample R61MH990009 | Raw hand-scored behavior in three session folders |
| 09 | Standardized: Sample R61MH990009 | The BIDS study converted from #08, with its raw BIDS dataset under `sourcedata/rawbids/` |
| 10 | Incoming: Sample R61MH990010 | A lab's first raw uploads, with no standardized Dandiset yet |

The award numbers are invented, in the styles contributors write them.
They use real NIH institute codes, so the cache reads them as NIH awards, and serials from `990001` up, far above any NIH has issued, so none matches a real grant.
They are in `AWARDS` at the top of the script.

## Running it

Get an API key from the sandbox: log in at https://dandi.sandbox.emberarchive.org, then open your account's "API Key".
Then, from the repository root:

```bash
EMBER_DANDI_SANDBOX_API_KEY=<your key> uv run sandbox/create_examples.py
```

`uv` installs what the script needs from the header at its top.
The examples belong to the account whose key you use.

Running it again is safe.
Each example is found by the number its title ends in, among that account's Dandisets.
Its metadata is set again, files already uploaded are left alone, and #01 is not published a second time.
To replace a file that has changed, delete it on the sandbox first.

To build and validate the files without touching the sandbox:

```bash
uv run sandbox/create_examples.py --dry-run
```

## Removing them

Delete them from the sandbox's web interface, or with `dandi delete` and each Dandiset's URL.
The archive deletes no Dandiset that has a published version, so #01 stays once published.
