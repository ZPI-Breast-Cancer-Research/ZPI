#!/bin/sh
# Production gateway: use the certificate in /etc/nginx/certs (tls.crt + tls.key, the hospital's),
# or make a self-signed one so the stack starts for a local test. Browsers warn about the
# self-signed one; never leave it in a real deployment.
set -e

dir=/etc/nginx/certs
if [ -s "$dir/tls.crt" ] && [ -s "$dir/tls.key" ]; then
    echo "$0: using the certificate in $dir"
    exit 0
fi

echo "$0: WARNING: no tls.crt/tls.key in $dir, making a self-signed certificate (test only)"
mkdir -p "$dir"
openssl req -x509 -newkey rsa:2048 -nodes -days 30 \
    -keyout "$dir/tls.key" -out "$dir/tls.crt" \
    -subj "/CN=${GATEWAY_SERVER_NAME:-localhost}" \
    -addext "subjectAltName=DNS:${GATEWAY_SERVER_NAME:-localhost},DNS:localhost,IP:127.0.0.1" \
    2>/dev/null
