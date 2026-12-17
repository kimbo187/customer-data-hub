# Customer Data Hub

[![CI](https://github.com/kimbo187/customer-data-hub/actions/workflows/ci.yml/badge.svg)](https://github.com/kimbo187/customer-data-hub/actions/workflows/ci.yml)

An invented gym chain sells memberships on its website, by phone and in the reception. Each system sends its own kind of file, and files arrive twice, late, corrected or cut in half. This project receives them safely, cleans them, and finds out which orders belong to the same customer.

On invented data where the right answer is known, **99.8% of the automatic matches are correct**. Joining on the same personal number, email or phone gives 97.9%, which means about ten times as many wrong pairs. [How it was measured](#how-often-is-it-right)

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
docker compose exec postgres psql -U hub -c "SELECT * FROM analytics.customers ORDER BY revenue DESC LIMIT 10"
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

## Who is the same customer?

The website has no personal numbers, phone sales has no email addresses, and people change numbers and misspell names. Is `Erik Al, +46701740634` on the website the same person as `Erik Ali, +46701740634` in phone sales?

The method is probabilistic record linkage ([`matching.py`](src/hub/matching.py)). Each detail that agrees or disagrees changes the probability:

- **A rare name counts more than a common one.** Two people called Anna Andersson may well be different people.
- **The model learns from known cases.** Where both orders have a personal number, the answer is already known. Those pairs show how often one person has a new phone or a misspelled name.
- **Some rules stand above the probability.** Two different personal numbers are never joined. A family with the same last name, phone and address is not one customer.
- **Unsure cases go to a person**, who sees why:

```text
$ docker compose exec airflow hub review
99%  same first name, phone; similar last name
  phone-P261211002: Erik Ali +46701740634
  web-W261208019: Erik Al +46701740634 erik.ali29@example.com 150 92

$ docker compose exec airflow hub decide phone-P261211002 web-W261208019 same --by kamal
```

- **Customers keep their id** when new orders arrive. If two customers turn out to be one person, the old id points to the new one.

### How often is it right?

`python -m hub.benchmark` creates 1,000 invented customers with misspellings, new phone numbers, moves and families, and compares the result with the truth. Average of 10 rounds, with the lowest and highest in parentheses:

| Method | Correct among joined pairs (precision) | Found of all true pairs (recall) |
|---|---|---|
| Same personal number | 100% | 32.0% (29.2–34.0) |
| Same personal number or email | 99.5% (98.8–100) | 61.2% (59.6–62.9) |
| Same personal number, email or phone | 97.9% (95.5–99.0) | 92.6% (91.8–93.7) |
| **This project, automatic** | **99.8% (99.4–100)** | **93.2% (92.4–94.4)** |
| **This project, after a person answered about 67 questions** | **99.8% (99.4–100)** | **97.4% (97.0–97.9)** |

The gain is mostly in precision. A wrong join mixes two people's data, which is worse than a customer who is counted twice. The last row assumes that every question is answered correctly.

The rounds in the table were not used while the method was developed. The result still depends on assumptions about how often people move, misspell and share a phone (`NOISE` in [`benchmark.py`](src/hub/benchmark.py)). On real data it has to be measured again, with a sample checked by hand.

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

The tests run against a real PostgreSQL database. They cover each fault above, and also a crash in the middle of a load. The matching is tested against the truth, and a test fails if its quality drops. One test works out the sales directly from the original files, without using any code from the project, and compares the result with the dbt tables. dbt has unit tests of its own for the cleaning rules.

GitHub Actions then starts the whole system with Docker and checks that the demo week gives exactly the expected result.

## Limits

- One computer and small files: a file is read into memory, with a limit of 50 MB.
- The matching handled 23,000 contacts in 77 seconds on two cores, but the time grows faster than the data. For millions of customers, [Splink](https://github.com/moj-analytical-services/splink) is a better choice and builds on the same theory. Here the method is written out in one file, so that every step can be read.
- Originals are deleted after 30 days, but orders in the database have no such limit yet.
- The tables are rebuilt in full on every run. That is simple and fast enough here, but larger data would need incremental models.
- Phone sales writes the whole name in one field. Without a comma, the last word is taken as the last name, so double last names are split wrongly.
- Alerts show up in Airflow and in the database. Sending them to email or Teams is not set up.
- The default secrets in `docker-compose.yml` are public. See [`.env.example`](.env.example) before using anything else than the demo.

## Next steps

1. Suggest a new mapping when a source changes its columns
2. A web app for uploads and decisions
