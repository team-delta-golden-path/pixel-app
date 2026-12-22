#!/bin/sh
# Makes the local database's TLS certificate, once. 70 is the postgres user in its image.
set -eu
[ -f /certs/server.key ] && exit 0
openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=db" \
  -addext "subjectAltName=DNS:db" -keyout /certs/new.key -out /certs/server.crt
chmod 644 /certs/server.crt
chmod 600 /certs/new.key
chown 70:70 /certs/new.key
mv /certs/new.key /certs/server.key
