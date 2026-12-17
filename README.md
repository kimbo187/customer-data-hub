# Customer Data Hub

[![CI](https://github.com/kimbo187/customer-data-hub/actions/workflows/ci.yml/badge.svg)](https://github.com/kimbo187/customer-data-hub/actions/workflows/ci.yml)

An invented gym chain sells memberships on its website, by phone and in the reception. Each system sends its own kind of file, and files arrive twice, late, corrected or cut in half. This project receives them safely, so the data can be trusted before anyone starts working with it.

**Built with:** Python, PostgreSQL, Airflow, S3-compatible storage, Docker and GitHub Actions.

![A run in Airflow: three sources loaded, and one task that reports the problems](docs/airflow.png)

## Try it

You need Docker. This starts everything and creates a week of synthetic files:

```bash
docker compose up --build
```

Open http://localhost:8080 to follow the run in Airflow, and see what happened to each file with:

```bash
docker compose exec airflow hub status
```

The run called `customer_data_intake` turns red the first time. That is intended: the demo week contains problems that someone needs to know about.

## What happens to a file

```mermaid
flowchart LR
    A[Inbox] --> B{Seen before?}
    B -- yes --> C[Registered as duplicate]
    B -- no --> D[Original encrypted<br>and stored unchanged]
    D --> E{Follows the<br>contract?}
    E -- no --> F[Rejected with reason<br>and alert]
    E -- yes --> G[Staging, as text]
    G --> H[Rows counted:<br>in = ok + bad + duplicate]
```

1. **Register.** Every delivery gets an id, a timestamp and a fingerprint (SHA-256) of its content.
2. **Keep the original.** The file is encrypted and stored exactly as it arrived. If something turns out to be wrong later, it can be loaded again from there.
3. **Check the contract.** Each source has a [contract](contracts) that says which columns, types and amounts to expect. A new source needs a new YAML file. New code is only needed for a new file format.
4. **Protect personal numbers.** They are replaced by a token before anything reaches staging.
5. **Load to staging.** Values stay as text. Guessing types this early is how phone numbers lose their leading zero.
6. **Reconcile.** The database refuses a loaded file where the counts do not add up.

## The faults in the demo week

| Day | What goes wrong | What the hub does |
|---|---|---|
| Every day | A wrong email, a wrong personal number, an order exported twice | Loads the rest and keeps the bad rows with the reason |
| 3 | The website sends the same file twice | Loads it once |
| 4 | Phone sales sends a corrected file | Replaces the first version and keeps the history |
| 5 | The reception file is cut off | Rejects it: 7 rows, when a normal day has about 20 |
| 6 | The website file never arrives | Opens an alert after the agreed time |
| 7 | Phone sales renames `Mobil` to `Mobilnr` | Rejects it, and names the new column |

When a small file turns out to be correct, a person decides:

```bash
docker compose exec airflow hub replay FILE_ID --accept-volume
```

## Design choices

- **Receiving and loading are separate steps.** If loading stops halfway, the original is safe, nothing has been written to staging, and the next run continues from there.
- **Running twice is harmless.** Airflow can retry, because a file is recognised by its content and loaded in one transaction.
- **An old file never replaces a newer one**, and a failed replay never removes data that was already loaded.
- **Problems are reported once.** The alert stays open in the database until a correct file arrives.
- **Error messages never repeat the value.** They end up in logs, and the value could be personal data.

## Personal data

- The token is made with a secret key, so the same person gets the same token from every source. The next step can match customers without seeing the number.
- The numbers themselves are encrypted in a separate schema, `vault`.
- Originals, and the content of rejected rows, are deleted after 30 days.
- This is pseudonymisation, not anonymisation. Names, emails and phone numbers are still readable in staging, because the matching step needs them. With real data, access to that schema must be limited.

All people here are invented. Personal numbers come from [Skatteverket's list of test numbers](https://www.dataportal.se/datasets/6_67959), phone numbers from the range that PTS has reserved for fiction, and email addresses use `example.com`.

## Tests

```bash
pip install -e ".[dev]"
createdb hub_test
pytest
```

The tests run against a real PostgreSQL database. They cover each fault above, and also a crash in the middle of a load. GitHub Actions then starts the whole system with Docker and checks that the demo week gives exactly the expected result.

## Limits

- One computer and small files: a file is read into memory, with a limit of 50 MB.
- Alerts show up in Airflow and in the database. Sending them to email or Teams is not set up.
- The default secrets in `docker-compose.yml` are public. See [`.env.example`](.env.example) before using anything else than the demo.

## Next steps

1. Clean the values and build tables with dbt
2. Find the same customer in different sources, and measure how often the match is right
3. Suggest a new mapping when a source changes its columns
4. A web app for uploads and decisions
