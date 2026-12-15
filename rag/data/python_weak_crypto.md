---
source: CodeGuardian sample - Weak cryptography and password hashing
url: https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html
topic: crypto
language: python
owasp_id: A02:2021
cwe_id: CWE-327
mandatory: true
---
# Weak cryptography in Python
## The problem
MD5 and SHA-1 are broken for security use. Fast hashes are unsuitable for passwords. `random` is not cryptographically secure.
## Secure pattern
Hash passwords with Argon2id, scrypt or bcrypt (for example `argon2-cffi`). Use `hashlib.sha256` or stronger for integrity, and the `secrets` module for tokens.
