# Connectors not bundled with midPoint

`make connectors` (tools/get_connectors.py) downloads them here and verifies the pinned SHA-256.
The jars are git-ignored. docker-compose.yml mounts this directory read-only as midPoint's
`icf-connectors` directory, so midPoint loads them at start-up.

| Connector | Version | Source | Licence |
|---|---|---|---|
| connector-keycloak (openstandia) | 2.0.0 | Maven Central `jp.openstandia.connector:connector-keycloak` | Apache 2.0 |

The LDAP, CSV and DatabaseTable connectors ship with midPoint itself.
