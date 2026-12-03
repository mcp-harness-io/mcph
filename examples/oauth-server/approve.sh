#!/usr/bin/env bash
# Stands in for the browser while record.sh runs `mcph server auth login`: a user who approves the sign-in
# at once. `mcph` runs it with the URL of the sign-in page (BROWSER="approve.sh %s"). The server of this
# folder signs in without a password and sends the browser back to the small web server that `mcph` starts,
# which is up a moment after the page is opened, so the request is tried again until it is.
for _ in $(seq 50); do
    curl -sfL -o /dev/null "$1" && exit 0
    sleep 0.2
done
exit 1
