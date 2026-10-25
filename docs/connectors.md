# Source connectors

A **source connector** pulls raw documents out of a system (a folder, an S3 bucket,
SharePoint, Confluence, a Git repo) so the ingestion pipeline can parse, chunk and index them.

```
connector.list_documents(since)  ->  RawDocRef(uri, mime_type, modified_at, metadata) ...
connector.fetch(ref)             ->  raw bytes
Normalizer().normalize(ref, bytes, ctx=..., source_id=...)  ->  NormalizedDoc (Markdown) | None
```

| Type | Reads from | Auth | Code |
|---|---|---|---|
| `local_fs` | A directory on disk | none | `ingestion/connectors/local_fs.py` |
| `s3` | An S3 / MinIO bucket | boto3 credential chain | `ingestion/connectors/s3.py` |
| `sharepoint` | One SharePoint document library | Entra ID app (client credentials) | `ingestion/connectors/sharepoint.py` |
| `confluence` | One Confluence Cloud space | Atlassian email + API token | `ingestion/connectors/confluence.py` |
| `git` | One branch of a Git repo over HTTPS | optional access token | `ingestion/connectors/git.py` |

Connectors are looked up by type in `ingestion/connectors/registry.py`; `build_connector(type, config)`
validates the config (unknown keys are rejected) and returns the connector.

## The one rule about secrets

**Secrets never go in connector config.** Config is stored in the database and shown in logs;
instead it holds the *name* of an environment variable that holds the secret
(`api_token_env`, `client_secret_env`, `token_env`). Put the secret in `.env`
(gitignored) or your deployment's secret store:

```dotenv
CONF_TOKEN=ATATT3x...        # one KEY=value per line, no spaces around '=', nothing else on the line
```

`.env` is not loaded automatically by the try-out script; pass `--env-file .env` to `uv run`.
If a token ever gets pasted somewhere it shouldn't (chat, logs, a commit), revoke it and make a new one.

## Supported formats

The normalizer picks a parser from the MIME type the source declares, falling back to a guess
from the file name.

| Format | Parser | Notes |
|---|---|---|
| `.txt`, `.md` | text | UTF-8; a BOM is dropped |
| `.html`, Confluence pages | BeautifulSoup | headings / lists / paragraphs → Markdown; scripts, styles and Confluence macro settings dropped |
| `.pdf` | pypdfium2 | pages with < 50 chars of text (scans) are OCR'd with Tesseract |
| `.docx` | python-docx | `Heading N` → `#`, tables → `a \| b \| c` rows |
| `.png`, `.jpg` | Tesseract OCR | only real PNG/JPEG files are opened |

Anything else is skipped with an `audit` warning, `reason=unsupported_format`; documents with no
text after parsing are skipped with `reason=empty_document`.

### Installing Tesseract (needed for images and scanned PDFs)

- **Docker worker image**: already installed (`infra/docker/worker.Dockerfile`).
- **Windows**: install the UB Mannheim build from <https://github.com/UB-Mannheim/tesseract/wiki>,
  then add `C:\Program Files\Tesseract-OCR` to `PATH` and open a new terminal.
  Check with `tesseract --version`.
- **macOS**: `brew install tesseract` · **Debian/Ubuntu**: `apt install tesseract-ocr`

## Trying a connector

`scripts/try_connector.py` builds a connector from `key=value` arguments, loads every document
and prints its URI, MIME type, content hash and title. Run it from the repo root:

```bash
uv run --env-file .env python -m scripts.try_connector <type> key=value ... [--show]
```

`--show` also prints each document's Markdown body. It needs no database, Celery or vector store.

---

## local_fs

Reads every regular file under `root` that matches `glob`. Symlinks are skipped, and `fetch`
refuses any path that resolves outside `root`.

| Key | Required | Default | Meaning |
|---|---|---|---|
| `root` | yes | | Directory to ingest |
| `glob` | | `**/*` | Which files, relative to `root` |

```bash
uv run python -m scripts.try_connector local_fs root=openspec/specs "glob=**/*.md" --show
```

URIs are root-relative (`document-ingestion/spec.md`), so doc ids survive the folder moving.

---

## s3 (AWS S3 or MinIO)

Lists every object under `prefix` in `bucket`.

| Key | Required | Default | Meaning |
|---|---|---|---|
| `bucket` | yes | | Bucket name |
| `prefix` | | `""` | Only keys starting with this |
| `region` | | boto3 default | e.g. `us-east-1` |
| `endpoint_url` | | AWS | Set for MinIO / other S3-compatible stores |

**Credentials** come from boto3's normal chain, never the config: `AWS_ACCESS_KEY_ID` /
`AWS_SECRET_ACCESS_KEY` env vars, `~/.aws/credentials`, or an instance/pod role.

### Local MinIO (dev)

`docker-compose.dev.yaml` runs MinIO (`bitnamilegacy/minio`; the official `minio/minio` images
were removed from Docker Hub) and creates the buckets `rag-raw-docs`, `rag-bm25-snapshots`,
`rag-eval` on first start.

1. `docker compose -f docker-compose.dev.yaml up -d minio`
2. Open the console at <http://localhost:9001>, log in `minioadmin` / `minioadmin`.
3. Open `rag-raw-docs` → **Upload** a few files (`.md`, `.pdf`, `.docx`, `.jpg` ...).
4. Put the keys in `.env`:
   ```dotenv
   AWS_ACCESS_KEY_ID=minioadmin
   AWS_SECRET_ACCESS_KEY=minioadmin
   ```
5. Run:
   ```bash
   uv run --env-file .env python -m scripts.try_connector s3 bucket=rag-raw-docs endpoint_url=http://localhost:9000 region=us-east-1 --show
   ```

### Real AWS S3

1. IAM → create a user (or role) with a policy allowing `s3:ListBucket` on the bucket and
   `s3:GetObject` on `arn:aws:s3:::<bucket>/*` — read-only is enough.
2. Create an access key for it and put it in `.env` as above (or use `aws configure`).
3. Run without `endpoint_url`: `... s3 bucket=<bucket> region=<region> prefix=docs/`

| Error | Cause |
|---|---|
| `NoCredentialsError` | No keys found — forgot `--env-file .env`? |
| `EndpointConnectionError` | MinIO not running, or wrong `endpoint_url` |
| `NoSuchBucket` | Bucket name typo |
| `AccessDenied` | Keys lack `ListBucket` / `GetObject` |

---

## sharepoint

Reads every file in one SharePoint document library (a Microsoft Graph "drive"), recursively,
using an Entra ID (Azure AD) app that signs in as itself (client-credentials flow, no user login).

| Key | Required | Meaning |
|---|---|---|
| `tenant_id` | yes | Entra ID tenant (directory) id |
| `client_id` | yes | App registration's Application (client) id |
| `client_secret_env` | yes | Name of the env var holding the client secret |
| `drive_id` | yes | Graph id of the document library |

### Setup

You need a Microsoft 365 tenant where you are (or can ask) an admin. A free developer tenant
from the Microsoft 365 Developer Program works for learning.

1. **Register an app**: <https://entra.microsoft.com> → *App registrations* → *New registration*.
   Any name, single tenant, no redirect URI. Copy the **Application (client) ID** and
   **Directory (tenant) ID** from its Overview page.
2. **Create a secret**: the app → *Certificates & secrets* → *New client secret*. Copy the
   **Value** (shown once) into `.env`: `SP_SECRET=...`
3. **Grant read access**: the app → *API permissions* → *Add a permission* → *Microsoft Graph* →
   **Application permissions** → `Files.Read.All` (or `Sites.Read.All`) → *Add*, then
   **Grant admin consent**. Without consent every call returns 403.
   (`Sites.Selected` is the least-privilege option for production: it limits the app to sites
   an admin explicitly grants.)
4. **Find the drive id**: open <https://developer.microsoft.com/graph/graph-explorer>, sign in, and call
   - `GET https://graph.microsoft.com/v1.0/sites/<tenant>.sharepoint.com:/sites/<site-name>` → copy `id`
   - `GET https://graph.microsoft.com/v1.0/sites/<site id>/drives` → copy the `id` of
     *Documents* (it starts with `b!`).
5. Run:
   ```bash
   uv run --env-file .env python -m scripts.try_connector sharepoint tenant_id=<tenant-id> client_id=<client-id> client_secret_env=SP_SECRET "drive_id=b!..." --show
   ```
   Quote `drive_id`: it contains `!`, which bash treats specially.

The access token is cached and refreshed a minute before it expires. URIs look like
`sharepoint://<drive>/<item>`; the file name, web URL and author go into metadata.

| Error | Cause |
|---|---|
| `400` / `401` on `login.microsoftonline.com` | Wrong tenant id, client id or secret (or the secret expired) |
| `403` from Graph | Permission missing or admin consent not granted |
| `404` from Graph | Wrong `drive_id` |

---

## confluence

Reads every current page in one **Confluence Cloud** space through the REST API v2, in storage
format (XHTML), which the HTML parser turns into Markdown. Data Center / Server is not supported
(it has no v2 API).

| Key | Required | Meaning |
|---|---|---|
| `base_url` | yes | Site URL **including `/wiki`**, e.g. `https://gnm24.atlassian.net/wiki` |
| `space_key` | yes | The space's short key |
| `username` | yes | The Atlassian account **email** that owns the token |
| `api_token_env` | yes | Name of the env var holding the API token |

### Setup

1. **Have a site.** Your sites are listed at <https://home.atlassian.com>. If none has Confluence,
   create a free one at <https://www.atlassian.com/software/confluence/free>. Opening
   `https://<site>.atlassian.net/wiki` must show Confluence, not "Page unavailable"
   (that page means the site name is wrong).
2. **Find the space key**: open any page in the space; the URL is
   `https://<site>.atlassian.net/wiki/spaces/`**`FH`**`/pages/...` — the bold part is the key.
3. **Find your account email**: <https://id.atlassian.com/manage-profile/profile-and-visibility>
   → *Email*. If you joined the site through an invite, it may differ from your usual email.
4. **Create an API token**: <https://id.atlassian.com/manage-profile/security/api-tokens> →
   **Create API token** — *not* "Create API token with scopes" (scoped tokens only work through
   `api.atlassian.com/ex/confluence/<cloudId>`, which this connector doesn't use). Copy it (shown
   once) into `.env` as `CONF_TOKEN=...`, logged in as the account from step 3.
5. Run:
   ```bash
   uv run --env-file .env python -m scripts.try_connector confluence base_url=https://gnm24.atlassian.net/wiki space_key=FH username=you@example.com api_token_env=CONF_TOKEN --show
   ```
   Expected output — one line per page, empty pages skipped:
   ```
   confluence://FH/164188    text/html    8ba7c9bdc25d  'FAQ hub'
   confluence://FH/164206    text/html    13f9a7ed60c6  'Learn how to use this space'
   ... audit ... reason=empty_document uri=confluence://FH/164253
   4 document(s) loaded
   ```

URIs look like `confluence://<SPACE>/<page id>`; the page title and web URL go into metadata.
Every run lists the whole space (v2 has no "modified since" filter) and skips older pages
client-side.

| Error | Cause |
|---|---|
| `Env var 'CONF_TOKEN' ... is not set` | Forgot `--env-file .env`, or the `.env` line isn't exactly `CONF_TOKEN=...` |
| `401` | Email / token mismatch |
| `404` on `/api/v2/spaces?keys=...` | Email / token don't belong to a user of this site (Confluence answers unauthenticated requests with 404), or `base_url` lacks `/wiki` |
| `Confluence space 'X' not found` | Wrong space key, or the account can't see the space |
| `uv` warns `Failed to parse environment file` | A `.env` line that isn't `KEY=value` (e.g. a bare token); fix the line — uv prints the bad text, so revoke the token if it was printed |

---

## git

Shallow-clones one branch over HTTPS into a temp directory and reads matching files from it.
The repo's `.git` directory lives outside the folder that's read, so it is never ingested.

| Key | Required | Default | Meaning |
|---|---|---|---|
| `repo_url` | yes | | `https://...` clone URL, **without** credentials in it |
| `branch` | | `main` | Branch to ingest |
| `glob` | | `**/*` | Which files, relative to the repo root |
| `token_env` | | none | Name of the env var holding an access token (private repos) |

Needs the `git` CLI on `PATH` (installed in the worker image). Only `https://` URLs are accepted;
`ssh`, `file://` and `user:token@host` URLs are rejected. The token is passed to git through
environment config as an HTTP header — never on the command line or in the URL.

### Public repo

```bash
uv run python -m scripts.try_connector git repo_url=https://github.com/OWNER/REPO.git branch=main "glob=**/*.md" --show
```

### Private repo (GitHub)

1. GitHub → *Settings* → *Developer settings* → *Fine-grained tokens* → *Generate new token*.
   Repository access: only the repo(s) you need. Permissions: **Contents: Read-only**.
2. Put it in `.env`: `GH_TOKEN=github_pat_...`
3. Run with `token_env=GH_TOKEN`:
   ```bash
   uv run --env-file .env python -m scripts.try_connector git repo_url=https://github.com/OWNER/REPO.git token_env=GH_TOKEN "glob=docs/**/*.md" --show
   ```

GitLab works the same with a personal/project access token with `read_repository`.

Notes:
- Quote `glob` so the shell doesn't expand `**`.
- Every file gets the HEAD commit's time as `modified_at` (a depth-1 clone has no per-file
  history). `since` is ignored because commit time isn't push time; unchanged files are skipped
  downstream by content hash. Each run re-clones.

| Error | Cause |
|---|---|
| `git executable not found on PATH` | Install git |
| `git clone failed (128): ... Remote branch X not found` | Wrong `branch` (many repos use `master`) |
| `git clone failed (128): ... Authentication failed` / `not found` | Private repo without a token, or the token lacks access |
| `repo_url must start with https://` / `must not embed credentials` | Use the plain HTTPS URL and `token_env` |

---

## Adding a new connector

1. Create `ingestion/connectors/<name>.py` with a Pydantic config model
   (`ConfigDict(extra="forbid", frozen=True)`; secrets as `*_env` names) and a class with
   `list_documents(since) -> Iterator[RawDocRef]` and `fetch(ref) -> bytes`.
2. `fetch` must refuse URIs that don't belong to its configured source (raise `PermissionError`).
3. Register it in `_REGISTRY` in `ingestion/connectors/registry.py`.
4. Add unit tests in `tests/test_connectors.py` (mock the network with `httpx.MockTransport`).
