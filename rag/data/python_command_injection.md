---
source: CodeGuardian sample - OS command injection in Python
url: https://cheatsheetseries.owasp.org/cheatsheets/OS_Command_Injection_Defense_Cheat_Sheet.html
topic: injection
language: python
owasp_id: A03:2021
cwe_id: CWE-78
mandatory: true
---
# OS command injection in Python
## The problem
Passing user input to a shell (`subprocess` with `shell=True`, `os.system`, `os.popen`) lets an attacker append extra commands with `;`, `&&` or backticks.
## Secure pattern
Call the program directly with an argument list and `shell=False`: `subprocess.run(["ping", "-c", "1", host], check=True)`. Validate input against an allow-list. Never build command strings from user input.
