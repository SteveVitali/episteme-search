# Contributing

Thank you for your interest in episteme-search.

## Issues are welcome

Bug reports, questions and ideas are welcome as GitHub issues. A good bug report says what you ran, what you expected
and what happened instead, with the commit you were on. For a security problem, do not open a public issue; follow
[SECURITY.md](SECURITY.md).

## Pull requests are not accepted for now

Outside pull requests are not accepted at this stage. The project is being built ticket by ticket against a ratified
specification ([`docs/episteme-search-spec.md`](docs/episteme-search-spec.md)), and every change has to fit that
chain and its records (`docs/tickets/`, `docs/build/`). Unsolicited pull requests will be closed without review. This
may change once the build is complete; this file will say so.

If you think something should change, please open an issue describing it instead.

## Working on a local copy

You need [uv](https://docs.astral.sh/uv/), Docker and GNU Make.

```sh
make sync     # create the virtual environment from uv.lock
make lint     # ruff, mypy and the lint harness, including the public-safety lint
make test     # the full suite: lint, migrations, unit, database, pipeline, contract and canary tests
```

`make test` starts a throwaway Postgres container and runs the tests on 4 worker processes; set `PYTEST_WORKERS` to
change that (`make test PYTEST_WORKERS=0` runs them one by one). No test touches the network. The public-safety lint also
runs on its own, with no dependencies: `python3 tests/lint/public.py`.

The `images` job runs the same database tests on the built `db` image. To run its step locally, build both images as
`.github/workflows/images.yml` does, start the `db` image with that file's `Start db` command on a port of your own,
migrate it with the `app` image (`python -m es.ops.migrate_and_gate`, `ES_DATABASE_URL` pointing at that port; on a
Docker host without host networking, through `host.docker.internal`), then run the two `pytest` commands of the step
"Migrate and schema tests on the built db" with `ES_TEST_DSN=postgresql://es_owner@127.0.0.1:<port>/es`. Remove the
container afterwards.

## License

By contributing (for example, by suggesting text in an issue) you agree that your contribution may be used under the
project's license, the Apache License 2.0 ([LICENSE](LICENSE)).
