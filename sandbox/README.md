# Example Dandisets on EMBER's sandbox

`create_examples.py` makes a set of example Dandisets on [EMBER's sandbox](https://dandi.sandbox.emberarchive.org), once.
They give the BBQS dashboard something to be built against while this cache reads the sandbox (see [#2](https://github.com/ember-cache/dashboard-summaries/issues/2)).
Every file is small and synthetic, and every person is fictional.

| Example | What it exercises |
|---|---|
| open-field behavior | NWB with the `behavior` modality, three subjects with four sessions each, an award written as `1R34DA059723-01` |
| chronic hippocampal recordings | NWB with the `ecephys` modality, two subjects with six sessions each over three weeks, two awards in one field (`U01DA063534; R61MH135106`) and a non-NIH funder |
| dyadic social behavior | BIDS with the `beh` datatype, two subjects with two sessions each, an award written with spaces (`R34 DA 059513`) |
| embargoed recording | An embargoed Dandiset, which the public summary leaves out |
| metadata only | A Dandiset with no assets, and an award with no activity code (`MH138309`) |

The award numbers are real BBQS ones, so the dashboard can test joining the examples to its grants.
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
Each example is found by its title among that account's Dandisets, its metadata is set again, and files already uploaded are left alone.

To build and validate the files without touching the sandbox:

```bash
uv run sandbox/create_examples.py --dry-run
```

## Removing them

Delete them from the sandbox's web interface, or with `dandi delete` and each Dandiset's URL.
Their titles all start with `Dashboard example:`.
