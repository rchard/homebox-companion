# Scan Locations deployment

Run these commands from the repository root. This Compose project builds
the checked-out scanner, uses the existing `homebox_default` Docker network
and serves the app on port 8092. The stock Companion runs separately.

1. Back up Homebox and `deploy/data`. Keep a private copy of `deploy/.env`
   with the backups. Finish active scans before changing versions.
2. For a new deployment, copy `deploy/.env.example` to `deploy/.env`, set
   permissions to 600 and supply the API key. Keep any existing provider
   settings when upgrading. Never commit this file or the data directory.
3. Build, start and check just the scanner.

```sh
export HBC_SCAN_TAG="$(git rev-parse --short=12 HEAD)"
docker compose -f deploy/compose.yaml build homebox-companion-scan
docker compose -f deploy/compose.yaml up -d --no-deps --no-build --pull never --wait homebox-companion-scan
curl --fail http://localhost:8092/api/version
```

Keep the deployed `HBC_SCAN_TAG` in `deploy/.env` for subsequent Compose
commands. The version endpoint reports the upstream version. Check the
running image tag with `docker inspect -f '{{.Config.Image}}' homebox-companion-scan`
and open `/scan-locations` to verify the custom UI.

To roll back, select the previous image tag and run the same `up` command.
Restore the corresponding settings and data backup if the format changed.
Handle Homebox upgrades separately and restore its matching database backup
before starting an older Homebox version.
