---
source: CodeGuardian sample - SQL injection in Python (write your own from OWASP / CWE material)
url: https://cheatsheetseries.owasp.org/cheatsheets/SQL_Injection_Prevention_Cheat_Sheet.html
topic: injection
language: python
owasp_id: A03:2021
cwe_id: CWE-89
mandatory: true
chunking: headings
---

# SQL injection in Python

## The problem
Building SQL text with string formatting (`%`, `.format()`, f-strings or `+`) lets user input change
the structure of the query. An attacker can read or modify data, or bypass authentication.

## Vulnerable pattern
```python
cursor.execute("SELECT * FROM users WHERE name = '%s'" % name)
cursor.execute(f"SELECT * FROM users WHERE id = {user_id}")
```

## Secure pattern
Use parameterised queries; the driver sends data separately from the SQL text.
```python
cursor.execute("SELECT * FROM users WHERE name = %s", (name,))
```
With an ORM, use its query API rather than raw SQL strings. Never build table or column names from
user input; if unavoidable, map them through an allow-list.
