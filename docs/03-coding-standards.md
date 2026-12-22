# Coding Standards — Personal Sports Analytics Platform

Status: **Draft v0.2 — pending review**
(v0.2: expanded from five lines to a full standard covering language version, tooling, project layout, style, testing, security, observability, and dependency management.)

Applies to all code in `src/`, `tests/`, `infra/`, and CI configuration. Any deviation from a rule stated here must be documented in a code comment at the deviation point.

## 1. Language and runtime

- **Python 3.12** minimum across all packages (`python_requires = ">=3.12"` in every `pyproject.toml`).
- **Type hints required everywhere**: function signatures, return types, class attributes. No untyped `Any` without an explanatory comment.
- `mypy` in strict mode (`--strict`) must pass with zero errors on every commit. Mypy configuration lives in `pyproject.toml` per package.

## 2. Dependency management

- **uv** is the package manager (lock files committed, reproducible installs).
- Each deployable unit (ingestion Lambda, processing Lambda, compaction Lambda, Streamlit app) has its own `pyproject.toml` and lock file under its `src/<module>/` directory.
- Shared utilities extracted into an internal `src/common/` package, installed as a path dependency.
- **Pin all dependencies to exact versions** in lock files. `pyproject.toml` may use compatible-release (`~=`) constraints; the lock file is the source of truth for reproducibility.
- Do not add a dependency for something the standard library covers. Prefer well-known, actively maintained packages.
- Avoid packages that have not had a release in the past 24 months without documenting why.

## 3. Project structure rules

Refer to `02-architecture.md §4` for the full layout. Additional rules:

- Each `src/<module>/` directory is an installable Python package (has `pyproject.toml` and `src/<module>/__init__.py`).
- **Dependency boundary enforcement** via `import-linter`:
  - `analytics` must not import `boto3`, `pyiceberg`, `s3fs`, `datalake`, `ingestion`, `processing`, or `app`.
  - `ingestion` must not import `processing`, `datalake`, `analytics`, `recommendations`, or `app`.
  - `datalake` is the only package permitted to import `pyiceberg` and `boto3`.
  - Violations fail the CI lint step.
- `notebooks/` is never imported by any `src/` module. Notebooks are for exploration only.

## 4. Code style

- **Formatter:** `ruff format` (replaces Black). No manual formatting.
- **Linter:** `ruff check` with the following rule sets enabled: `E`, `W`, `F`, `I` (isort), `B` (flake8-bugbear), `UP` (pyupgrade), `SIM` (flake8-simplify), `ANN` (type annotations). Configuration in root `pyproject.toml`.
- Both `ruff format --check` and `ruff check` must pass with zero warnings on every commit.
- **Maximum line length:** 100 characters.
- **Import order:** standard library → third-party → internal (`src/`) packages. `ruff`'s isort handles this automatically.
- **No `print()` in production code.** Use the structured logger (§7). `print()` is permitted only in `notebooks/` and in `__main__` blocks for CLI tools.
- **No magic numbers.** Named constants or Pydantic settings for all configurable values.
- **No mutable default arguments.**

## 5. Naming conventions

- Modules and packages: `snake_case`.
- Classes: `PascalCase`.
- Functions, methods, variables: `snake_case`.
- Constants: `UPPER_SNAKE_CASE`.
- Type aliases: `PascalCase` with a `Type` suffix where ambiguous (e.g. `ActivityDataFrameType`).
- Pydantic models: `PascalCase`, named after what they represent (`ActivityRecord`, not `ActivityModel`).
- Private functions and attributes: single leading underscore (`_`). Double underscore only when name-mangling is genuinely needed (rare).

## 6. Testing

- **Framework:** `pytest` with `pytest-cov`.
- **Coverage target:** 90% line coverage on `analytics/` and `processing/` (enforced in CI with `--cov-fail-under=90`). Coverage is measured per package, not globally.
- **Unit tests** (`tests/unit/`): test one function or class in isolation. No network calls, no S3, no DynamoDB. Use `pytest` fixtures and `polars.testing` / plain dicts for DataFrames.
- **Integration tests** (`tests/integration/`): may use MinIO (S3-compatible, started by `pytest` via Docker Compose), `moto` for Glue/DynamoDB stubs, and real FIT/TCX/GPX fixture files in `tests/fixtures/`.
- **Naming:** test files mirror the module they test (`src/analytics/volume.py` → `tests/unit/analytics/test_volume.py`).
- **Parametrise** over edge cases (empty streams, missing HR data, zero-distance activities, all-sport combinations) rather than writing one large test per function.
- **No `time.sleep()` in tests.** Mock time-dependent logic via `freezegun` or dependency injection.
- **Fixtures:** define shared fixtures in `conftest.py` at the nearest scope. Do not share state between tests.
- Every analytics function that implements a published formula (TRIMP, ACWR, naismith pace correction) must have a docstring citing the source, and a test with a worked example from that source.

## 7. Structured logging

- Use the `structlog` library throughout. Never use `print()` or the standard `logging` module directly in production code.
- Every log entry must include at minimum: `timestamp`, `level`, `module`, `event`.
- Lambda handlers add: `aws_request_id`, `function_name`, `run_id` (a UUID generated per invocation).
- Processing and ingestion handlers add: `activity_id` (when in a per-activity context), `sport`, `zone` (raw / validated / curated).
- **Never log credentials, tokens, raw PII, or Garmin API responses in full.** Log counts and IDs only. If a Garmin response body must be logged for debugging, truncate to the first 200 characters and add `truncated=true`.
- Log levels:
  - `DEBUG`: loop internals, per-record processing (disabled in production Lambda env).
  - `INFO`: phase start/end, counts, sync bookmark updates.
  - `WARNING`: retried operations, missing-but-optional fields, Garmin fields not in schema.
  - `ERROR`: caught exceptions with full context; always include the exception type and message.
  - `CRITICAL`: only for unrecoverable failures that must page someone (use sparingly).
- Logs are written to stdout/stderr (Lambda and Fargate forward to CloudWatch automatically); no file handlers.

## 8. Security

- **No hard-coded credentials, tokens, ARNs, account IDs, or region strings in source code.** All are injected via environment variables (Lambdas) or IAM task roles (Fargate), populated by Terraform outputs.
- Retrieve secrets via `boto3` Secrets Manager at cold-start only; cache in a module-level variable for the lifetime of the Lambda execution environment (never log the value).
- Validate all external inputs with Pydantic before processing:
  - Garmin API responses: parse against a Pydantic model; unexpected fields are allowed (`model_config = ConfigDict(extra='ignore')`) but logged as warnings.
  - User-supplied values from DynamoDB settings: validated before use.
- Use parameterised queries / pyiceberg's typed API; never build query strings by concatenating user input.
- Dependencies are audited by `pip-audit` (or `uv audit`) in CI on every pull request; known vulnerabilities with no fix block merging.

## 9. Error handling

- Catch specific exceptions, not bare `except Exception` or `except:`. If a broad catch is unavoidable, re-raise after logging.
- Lambda handlers must not silently swallow exceptions. Uncaught exceptions propagate to the Lambda runtime (which records the failure and triggers retry/alarm logic).
- Distinguish **retriable errors** (transient network, Garmin 429/503) from **permanent errors** (schema validation failure, activity already deleted). Retriable errors raise; permanent errors flag the item in DynamoDB and continue processing the rest.
- Use custom exception classes in `src/common/exceptions.py` for domain errors (`GarminAuthError`, `SchemaValidationError`, `IcebergMergeError`, etc.) so callers can catch precisely.

## 10. Infrastructure as code (Terraform)

- **Terraform 1.9+**; use the AWS provider `~= 5.0`.
- All resources tagged: `Project = "garmin-analytics"`, `Environment = "prod"`, `ManagedBy = "terraform"`.
- No hardcoded AMI IDs, account IDs, or region strings outside of `variables.tf` or `terraform.tfvars`.
- `terraform fmt` and `terraform validate` must pass on every commit (enforced in CI).
- `tfsec` or `checkov` security scan on every pull request; high-severity findings block merging.
- Remote state: S3 backend + DynamoDB locking (bootstrap script provided in `infra/bootstrap/`).
- Modules are versioned with a `version` output; breaking changes bump the major version.

## 11. CI/CD (GitHub Actions)

- Workflows live in `.github/workflows/`.
- **On every push / pull request:**
  1. `ruff format --check` + `ruff check`
  2. `mypy --strict` per package
  3. `import-linter` boundary check
  4. `pytest tests/unit/` with coverage gate
  5. `pip-audit` / `uv audit`
  6. `terraform fmt -check` + `terraform validate`
  7. `tfsec` / `checkov`
- **On merge to `main`:**
  1. All above checks (must pass)
  2. `pytest tests/integration/` (against MinIO + moto containers)
  3. Build the Lambda zip packages (Linux wheels, Python 3.12) and fail if any exceeds 250 MB unzipped
  4. `terraform plan` (output stored as PR artifact)
  5. `terraform apply` (manual approval gate via GitHub Environment protection)
  6. Smoke tests
- AWS credentials for CI use an OIDC-federated IAM role (no long-lived access keys in GitHub secrets).
- Branch protection: `main` requires at least one passing CI run; direct pushes to `main` are blocked.

## 12. Git conventions

- **Branch naming:** `feat/<short-description>`, `fix/<short-description>`, `chore/<short-description>`, `docs/<short-description>`.
- **Commit messages:** imperative mood, 72-character subject line, body explaining *why* not *what*. Reference the FR or decision number where applicable (e.g. `feat: add ACWR computation (FR-10.1)`).
- No committed secrets, no `.env` files, no `terraform.tfvars` with real values (use `.gitignore`).
- `notebooks/` outputs are stripped before commit (`nbstripout` pre-commit hook).
- Pre-commit hooks (`pre-commit` framework): `ruff format`, `ruff check --fix`, `nbstripout`, trailing-whitespace, end-of-file newline.
