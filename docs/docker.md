### Docker deployment notes

#### Development

##### Building and running the stack

Laxy (and associated services) can run under Docker Compose.

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml build --build-arg GIT_COMMIT=$(git log -1 --format=%H)
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d
```

Once running, to watch the logs:
```bash
docker compose logs -f -t
# or for just one service (eg django)
# docker compose logs -f -t django
```

To manually create the admin user (`docker-compose.dev.yml` does this itself using
the `LAXY_ADMIN_USERNAME` and `LAXY_ADMIN_PASSWORD` environment variables):

```bash
docker container exec -it laxy_django_1 \
  python manage.py shell -c "from django.contrib.auth import get_user_model; User = get_user_model(); \
                             User.objects.filter(username='admin').count() or \
                             User.objects.create_superuser('admin', 'admin@example.com', 'adminpass')"
```

To pull down the stack, do:
```bash
docker compose down
```

##### Database dumps and migrations

Migrate database in Docker container:
```bash
export LAXY_ENV=dev

# or if the container isn't running:
docker compose -f docker-compose.yml -f docker-compose.${LAXY_ENV}.yml run django python manage.py migrate
```

Run an ad-hoc data migration script (rare task):
```bash
docker compose -f docker-compose.yml -f docker-compose.${LAXY_ENV}.yml exec django /bin/bash -c \
  "/app/manage.py shell < /app/scripts/ad-hoc-migrations/add-strandedness-metadata.py"
```

Dump fixtures (JSON formatted database records):
```bash
docker compose -f docker-compose.yml -f docker-compose.${LAXY_ENV}.yml run django python manage.py dumpdata --indent 2

# Just the defined ComputeResource records:
docker compose -f docker-compose.yml -f docker-compose.${LAXY_ENV}.yml run django python manage.py dumpdata \
       laxy_backend.computeresource \
       --indent 2

# Or a single model of interest, by primary key:
docker compose -f docker-compose.yml -f docker-compose.${LAXY_ENV}.yml run django python manage.py dumpdata \
       laxy_backend.sampleset \
       --pks 3lSCcJPlvkMq1oCO6hM4XL \
       --indent 2
```

Load fixtures:
```bash
# Copy the fixtures to the container (if not already there)
docker cp fixtures.json laxy_django_1:/tmp/
# Apply fixture to the database via Django's loaddata command
docker container exec -it laxy_django_1  python manage.py loaddata /tmp/fixtures.json
# Remove copy of fixtures from container, may contain secrets
docker exec -it laxy_django_1 rm /tmp/fixtures.json
```

Dropping the test database when it's in use (eg, if tests we terminate prematurely before cleanup). 
Run `psql`:
```postgresql
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE datname = 'test_laxy';
DROP DATABASE test_laxy;
```

Dropping all tables (careful !):
```bash
 docker compose -f docker-compose.yml -f docker-compose.${LAXY_ENV}.yml \
   run db /bin/bash -c \
   'echo -e "DROP SCHEMA public CASCADE;\n CREATE SCHEMA public;" | PGPASSWORD=postgres psql -h db -p 5432 -w postgres postgres'
```

###### Cloning the Postgres data volume

In the Docker Compose setup the Postgres database lives in an attached volume container
named `laxy_dbdata` (`dbdata`, as defined by `PGDATA` in `docker-compose.yml`).

Assuming the Postgres service is called `db` and it's data volume is `dbdata`,
we can export a tar archive of the database files like:

```bash
DBTAR=postgres-dbdata-$(date +%s).tar
docker compose run --no-deps --rm -v dbdata:/var/lib/postgresql/data/pgdata -v $(pwd):/backup db tar cvf /backup/${DBTAR} /var/lib/postgresql/data/pgdata

# We can also do this with plain Docker, if we use the correct container name (eg laxy_db_1_*)
# docker run --rm --volumes-from laxy_db_1 -v $(pwd):/backup busybox tar cvf /backup/${DBTAR} /var/lib/postgresql/data/pgdata
```

We can copy this archive back into a new volume container (`database_copy`) like:

```bash
# DBTAR=postgres-dbdata-*.tar
DBVOLNAME=database_copy
# DBVOLNAME=laxy_dbdata
docker compose stop db
docker volume create ${DBVOLNAME}
docker run --rm -v ${DBVOLNAME}:/var/lib/postgresql/data/pgdata  -v $(pwd):/backup busybox tar xvf /backup/${DBTAR}
docker compose start db
```

To clone the volume 'directly' into a new volume, use the 
`docker_clone_volume.sh` script found here: https://github.com/gdiepen/docker-convenience-scripts like:

```bash
./docker_clone_volume.sh laxy_dbdata laxy_dbdata.bak
./docker_get_data_volume_info.sh
```


##### To manually restart just the `django` service without bringing the whole stack down/up
```bash
docker compose restart django
```

##### To tail logs for a particular service/container
```bash
docker compose logs --timestamps --tail="10" -f django
```

#### Production

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml build
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

The `django` container runs `makemigrations --check` before `migrate` on start, and exits if a model change has no migration file. Commit the migration and redeploy; migrations are never generated on prod.

#### Reverse proxy, TLS and WAF (Caddy)

The `caddy` service (`docker/laxy-static-caddy/`) serves the frontend and `backend_static` files, reverse-proxies the API to the `django` replicas, and obtains and renews TLS certificates from Let's Encrypt. The site addresses are `LAXY_FRONTEND_URL` and `LAXY_FRONTEND_API_URL` from `.env`, so a port in the URL (as on dev, `https://dev.laxy.io:8002`) is served on that port. Port 80 must be reachable for the ACME HTTP-01 challenge and the HTTP to HTTPS redirect.

- Certificates and the ACME account live in the `caddy_data` volume. Don't delete it, or every start re-issues certificates and runs into Let's Encrypt rate limits.
- Certificate status: `docker compose ... logs caddy | grep -i certificate`, or look under `/data/caddy/certificates` in the container.
- Access logs (JSON) are written to `/data/logs/access.log` in the container and rotated at 100 MiB. `access_token` values are cut to their first 6 characters and the `Authorization` header is replaced with `REDACTED`. Django and Celery logs shorten tokens the same way (JWTs to their last 6 characters, via `laxy.utils.install_log_token_redaction`).

The [caddy-waf](https://github.com/fabriziosalmi/caddy-waf) module inspects every request. It is built from source with `docker/laxy-static-caddy/caddy-waf-redact-uri.patch` applied, which stops its per-request log line recording `access_token` values; caddy-waf is AGPL-3.0, and the patch in this repo is our modified source. Its rules start in log-only mode, so nothing is blocked yet; matches go to `/data/logs/waf.json` (and the container logs) to show what normal traffic looks like before rules are tightened. To list the rules that matched:

```bash
docker compose ... exec caddy sh -c 'grep "Rule action" /data/logs/waf.json' | jq -r .rule_id | sort | uniq -c | sort -rn
```

Site-specific rules that shouldn't be in this public repo go in `caddy/waf.d/` in the checkout (gitignored), which is mounted at `/etc/caddy/waf.d`. Every `*.caddy` file there is included in the `waf` block, eg `caddy/waf.d/local.caddy`:

```caddyfile
rule_file /etc/caddy/waf.d/local-rules.json
```

The rule file format is described in the caddy-waf [rules docs](https://github.com/fabriziosalmi/caddy-waf/blob/main/docs/rules.md); use `"action": "block"` for rules that should block. Rule files are reloaded when they change. After adding or changing a `.caddy` file, run `docker compose ... exec caddy caddy reload --config /etc/caddy/Caddyfile`. To take the WAF out of the request path, set `LAXY_WAF=off` in `.env` and recreate the `caddy` container.

Site-specific access rules go in `caddy/site.d/` (gitignored), mounted at `/etc/caddy/site.d`. Every `*.caddy` file there is included at the start of both the frontend and API site routes, before the WAF. For example, to allow only some networks and show everyone else a message, `caddy/site.d/ip-allowlist.caddy`:

```caddyfile
@offsite {
	not remote_ip 192.0.2.0/24 2001:db8::/32
	# Let an uptime monitor reach the health check
	not path /api/v1/ping/
}
header @offsite Content-Type "text/html; charset=utf-8"
header @offsite Cache-Control "no-store"
respond @offsite <<HTML
	<!doctype html><title>Access restricted</title><p>Please connect to the VPN.</p>
	HTML 403
```

Caddy only sees the real client address if nothing in front of it rewrites the source (Docker's default iptables port publishing preserves it). Check `remote_ip` in `/data/logs/access.log` before relying on `remote_ip` matchers. To turn a file off, rename it so it no longer ends in `.caddy`. After adding, renaming or editing a file, run `docker compose ... exec caddy caddy reload --config /etc/caddy/Caddyfile`; an invalid config is rejected and the running one is kept.

#### Container users

The Laxy image runs as `laxy` (uid/gid 999), and prod sets `user: laxy` on the app services. The `celerybeat-schedule` volume must be owned by 999:

```bash
docker run --rm -v laxy_celerybeat-schedule:/v alpine chown -R 999:999 /v
```

In dev, local-dev and the unit tests, the services that bind-mount the checkout at `/app` run as `LAXY_UID:LAXY_GID`, so files they write belong to whoever owns the checkout. `compose.sh` and `just` set these from `id -u` / `id -g`; set them yourself if you call `docker compose` directly.

Checkouts used with older, root-running containers may contain root-owned `__pycache__`, `node_modules` or `laxy_frontend/dist/backend_static` files. Fix them once with:

```bash
docker run --rm -v "$PWD":/w alpine sh -c \
  "find /w -path /w/.fake-cluster-scratch -prune -o -user 0 -exec chown -h $(id -u):$(id -g) {} +"
```

The `caddy` image runs as uid/gid 1000 and binds ports 80 and 443 without capabilities, since Docker lets unprivileged processes bind low ports inside a container.

The app services and `caddy` also set `no-new-privileges` and `cap_drop: ALL` (the `x-app-hardening` anchor in `docker-compose.yml`), so they can't gain privileges through setuid binaries and hold no capabilities. `fake-cluster` is unaffected, since it needs root for sshd and Slurm.

`scripts/check-container-users.sh` (run in CI) fails if the image or a prod app service runs as root, or a prod app service is missing either setting.
