---
source: CodeGuardian sample - Hard-coded credentials
url: https://cwe.mitre.org/data/definitions/798.html
topic: secrets
language: any
owasp_id: A07:2021
cwe_id: CWE-798
mandatory: true
---
# Hard-coded credentials
## The problem
Passwords, API keys and tokens written in source code are exposed to everyone with repository access and remain in git history forever.
## Secure pattern
Load secrets at runtime from a secret store (Azure Key Vault, managed identity) or environment variables. Rotate any secret that was ever committed. Scan commits with Gitleaks.
