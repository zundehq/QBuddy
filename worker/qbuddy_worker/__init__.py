"""QBuddy's worker: the program that reads the developer's files in QBuddy's sandbox.

It is started once per project session by the host service, through the
sandbox runtime's `exec`, and kept running. It reads requests on standard
input and answers on standard output, one JSON object per line (see
protocol.md beside this file). It reaches nothing outside the sandbox, and
the sandbox gives it no way to.

It never runs the developer's code: it reads files. Running the code is the
program builder's, which comes later.
"""

PROTOCOL = 1
