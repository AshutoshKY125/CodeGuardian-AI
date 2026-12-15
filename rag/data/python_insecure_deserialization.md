---
source: CodeGuardian sample - Insecure deserialization in Python
url: https://cheatsheetseries.owasp.org/cheatsheets/Deserialization_Cheat_Sheet.html
topic: deserialization
language: python
owasp_id: A08:2021
cwe_id: CWE-502
mandatory: true
---
# Insecure deserialization in Python
## The problem
`pickle.loads`, `marshal.loads` and `yaml.load` without a safe loader can execute arbitrary code when given attacker-controlled data.
## Secure pattern
Use data-only formats such as JSON. For YAML use `yaml.safe_load`. Never unpickle data from untrusted sources; if unavoidable, sign and verify it first with an HMAC.
