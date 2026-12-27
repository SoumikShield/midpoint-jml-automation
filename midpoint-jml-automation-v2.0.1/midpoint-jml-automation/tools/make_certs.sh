#!/usr/bin/env bash
# Create a private lab CA and a TLS server certificate for the directory (hardened profile).
#
#   certs/ca.crt               lab CA (imported into midPoint's JVM truststore by the truststore_init service)
#   certs/ldap/{ca.crt,ldap.crt,ldap.key}
#                              mounted into OpenLDAP; SAN = ldap (Docker service name) and localhost
#
# The private keys never leave certs/ (git-ignored). Re-running keeps existing files unless FORCE=1.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=certs
DAYS=${DAYS:-825}

if [[ -f $OUT/ldap/ldap.crt && "${FORCE:-}" != "1" ]]; then
  echo "certs/ already present (FORCE=1 to recreate)"; exit 0
fi
command -v openssl >/dev/null || { echo "openssl is required (on Windows run make from WSL2)"; exit 1; }

umask 077
mkdir -p "$OUT/ldap"
openssl req -x509 -newkey rsa:3072 -sha256 -nodes -days "$DAYS" \
  -subj "/O=GlobalTech Solutions Lab/CN=GlobalTech Lab CA" \
  -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" \
  -keyout "$OUT/ca.key" -out "$OUT/ca.crt" 2>/dev/null
openssl req -newkey rsa:3072 -sha256 -nodes \
  -subj "/O=GlobalTech Solutions Lab/CN=ldap" \
  -keyout "$OUT/ldap/ldap.key" -out "$OUT/ldap/ldap.csr" 2>/dev/null
printf 'subjectAltName=DNS:ldap,DNS:localhost\nextendedKeyUsage=serverAuth\nkeyUsage=critical,digitalSignature,keyEncipherment\nbasicConstraints=critical,CA:FALSE\n' > "$OUT/ldap/ext.cnf"
openssl x509 -req -sha256 -days "$DAYS" -in "$OUT/ldap/ldap.csr" -CA "$OUT/ca.crt" -CAkey "$OUT/ca.key" \
  -CAcreateserial -extfile "$OUT/ldap/ext.cnf" -out "$OUT/ldap/ldap.crt" 2>/dev/null
cp "$OUT/ca.crt" "$OUT/ldap/ca.crt"
rm -f "$OUT/ldap/ldap.csr" "$OUT/ldap/ext.cnf" "$OUT/ca.srl"
# slapd runs as an unprivileged user inside the container and must read the key
chmod 0644 "$OUT/ca.crt" "$OUT/ldap/ca.crt" "$OUT/ldap/ldap.crt"
chmod 0644 "$OUT/ldap/ldap.key"
chmod 0700 "$OUT" ; chmod 0755 "$OUT/ldap"
echo "lab CA and LDAP server certificate written to $OUT/ (valid $DAYS days)"
openssl x509 -in "$OUT/ldap/ldap.crt" -noout -subject -ext subjectAltName 2>/dev/null | sed 's/^/  /'
