# Customer Data Hub

[![CI](https://github.com/kimbo187/customer-data-hub/actions/workflows/ci.yml/badge.svg)](https://github.com/kimbo187/customer-data-hub/actions/workflows/ci.yml)

An invented gym chain sells memberships on its website, by phone and in the reception. Each system sends its own kind of file, and files arrive twice, late, corrected or cut in half. This project receives them safely, cleans them and builds sales tables that can be trusted.

**Built with:** Python, PostgreSQL, dbt, Airflow, S3-compatible storage, Docker and GitHub Actions.

![A run in Airflow from the first version: three sources loaded, and one task that reports the problems](docs/airflow.png)

## Try it

You need Docker. This starts everything and creates a week of synthetic files:

```bash
docker compose up --build
```

Open http://localhost:8080 to follow the run in Airflow, and see what happened to each file with:

```bash
docker compose exec airflow hub status
docker compose exec postgres psql -U hub -c "SELECT * FROM analytics.daily_sales ORDER BY 1, 2"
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

## From staging to reports

dbt cleans the orders and builds the tables, with tests between the steps:

```mermaid
flowchart LR
    S[staging.current_orders] --> W[clean_web_orders] & P[clean_phone_orders] & R[clean_reception_orders]
    W & P & R --> C[cleaned_orders<br>latest version of each order]
    C --> T{Tests pass?}
    T -- yes --> O[analytics.orders] --> D[daily_sales] & E[daily_seller_sales]
    T -- no --> K[Reports keep the<br>last good tables]
```

The same purchase looks different in each system. After cleaning, the formats agree:

| | Website | Phone sales | Reception | After cleaning |
|---|---|---|---|---|
| Phone | `+46701740605` | `701740605` | `070-174 06 05` | `+46701740605` |
| Name | `åke` + `Öberg` | `Öberg, Åke` | `ÅKE` + `ÖBERG` | `Åke` + `Öberg` |
| Date | `2026-12-03T14:05:00` | `2026-12-03` | `03/12/2026` | `2026-12-03` |
| Cancelled | `cancelled` | `Ånger` | `MAK` | `cancelled` |

- **A lost file is not shown as zero sales.** `daily_sales` has a row for every day and source, and `file_loaded` says whether the number can be trusted.
- **A cancellation can arrive days later.** The same order is then sent again, and the latest version counts.
- **An unknown status stops the build.** It is not guessed. The reports keep the last good tables until [`status_map.csv`](dbt/seeds/status_map.csv) has been updated.
- **A phone number that cannot be read becomes empty**, and the run gives a warning that points to the row.

## The faults in the demo week

| Day | What goes wrong | What the hub does |
|---|---|---|
| Every day | A wrong email, a wrong personal number, an order exported twice | Loads the rest and keeps the bad rows with the reason |
| 3 | The website sends the same file twice | Loads it once |
| 4 | Phone sales sends a corrected file | Replaces the first version and keeps the history |
| 5 | The reception file is cut off | Rejects it: 7 rows, when a normal day has about 20 |
| 5 | Phone sales sends an order from day 2 again, now cancelled | Counts it once, as cancelled |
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
- The role `hub_analyst` can read the `analytics` schema, which has no contact details, and nothing else.
- This is pseudonymisation, not anonymisation. Names, emails and phone numbers are still readable in `staging` and `restricted`, because the matching step needs them.

All people here are invented. Personal numbers come from [Skatteverket's list of test numbers](https://www.dataportal.se/datasets/6_67959), phone numbers from the range that PTS has reserved for fiction, and email addresses use `example.com`.

## Tests

```bash
pip install -e ".[dev]"
createdb hub_test
pytest
```

The tests run against a real PostgreSQL database. They cover each fault above, and also a crash in the middle of a load. One test works out the sales directly from the original files, without using any code from the project, and compares the result with the dbt tables. dbt has unit tests of its own for the cleaning rules.

GitHub Actions then starts the whole system with Docker and checks that the demo week gives exactly the expected result.

## Limits

- One computer and small files: a file is read into memory, with a limit of 50 MB.
- The tables are rebuilt in full on every run. That is simple and fast enough here, but larger data would need incremental models.
- Phone sales writes the whole name in one field. Without a comma, the last word is taken as the last name, so double last names are split wrongly.
- Alerts show up in Airflow and in the database. Sending them to email or Teams is not set up.
- The default secrets in `docker-compose.yml` are public. See [`.env.example`](.env.example) before using anything else than the demo.

## Next steps

1. Find the same customer in different sources, and measure how often the match is right
2. Suggest a new mapping when a source changes its columns
3. A web app for uploads and decisions
