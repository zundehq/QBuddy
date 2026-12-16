# The worker's protocol, version 1, and the builder's, version 2

Between the host service and the worker in QBuddy's sandbox. The host starts the worker with `openshell sandbox exec … -- python -I -m qbuddy_worker ROOT`, writes requests to its standard input and reads answers from its standard output. Each request and each answer is one JSON object on one line. Answers come in the order of the requests, one for each; the first line is `ready`, before any answer. What the worker writes on standard error is for a person.

The host sends a file into the sandbox first, with the sandbox runtime's `upload`, then says it has. The worker trusts no path: one that is absolute, has an empty part, `.` or `..`, or leads out of ROOT by a link, is refused.

## Requests

| Request | Means |
|---|---|
| `{"op":"seen","path":P,"sha256":D}` | The file at P, under ROOT, has just been sent; D is the digest of the bytes the host sent |
| `{"op":"gone","path":P}` | The file at P no longer exists on the host: remove it |
| `{"op":"ping","id":X}` | Answer at once |

## Answers

| Answer | Means |
|---|---|
| `{"kind":"ready","protocol":1,"python":…,"qiskit":…,"import_ms":N,"root":…}` | The worker has started and imported Qiskit |
| `{"kind":"reading","path":P,"sha256_host":D,"here":true,"sha256":E,"same":B,"bytes":N,"reading":R,"took_ms":T}` | What the worker found at P: E is the digest of the bytes it read, `same` whether E is D. R is the reading. `here` is false, with `why`, if there was no file to read |
| `{"kind":"gone","path":P,"removed":B}` | Whether a file was there to remove |
| `{"kind":"pong","id":X}` | The answer to `ping` |
| `{"kind":"refused","why":…}` | A request that could not be understood or was not allowed; `path` if it had one |

## Readings

| File | Reading |
|---|---|
| `*.py` | `{"type":"python","parses":true}`, or `parses: false` with `line`, `column` and `message` |
| `*.ipynb` | `{"type":"notebook","readable":true,"code_cells":N,"parses":B}`, with `cell`, `line`, `column` and `message` for the first code cell that does not parse. Lines that are IPython's and not Python (`%…`, `!…`, `…?`) are blanked first. `readable: false` with `message` if it is not a notebook |
| `*.qpy` | `{"type":"qpy","readable":true,"circuits":[…]}`: for each circuit its `name`, `qubits`, `clbits`, `size`, `depth`, `two_qubit_gates` and `gates`, the count of each gate by name |
| anything else | `{"type":"file"}`: the file is there and its digest is known |
| any, when reading failed | `{"type":"unread","why":…}`: the reader failed, or took longer than 10 s |

# The builder's protocol, version 2

Between the host service and the program builder, the second process in QBuddy's sandbox. The host starts it with `openshell sandbox exec … -- python -I -m qbuddy_worker.builder ROOT`, and, when cards are asked for, a second one with `--slow`: the builder that checks proposals, which has the slow analysers. Requests and answers are one JSON object a line, as the worker's are; the first line is `ready`. An `analyse` is answered with several lines, the last of them `analysed`. **The builder runs the developer's code**, in a child process for each build.

## Requests

| Request | Means |
|---|---|
| `{"op":"build","id":X,"entry":P,"device":D,"time_limit":S}` | Run the Python file or notebook at P, under ROOT, once, with IBM's service replaced, for device D; stop it after S seconds (30 if not given, at most 600) |
| the same, with `"edit":{"path":F,"sha256":B,"data":…}` | Run it in a copy of ROOT, in `/tmp`, in which the file F, whose digest must be B, has the bytes `data` (base64, at most 32 MiB). The copy is removed after |
| `"file":N` in place of `"data":…`, in `hold`, `results` and `figures` | The same bytes, uploaded by the host into `inbox/`, beside ROOT, as a file named N, their SHA-256: read once and removed. OpenShell streams at most 4 MiB into a process's standard input over its whole life, so the host sends large bytes this way |
| `{"op":"hold","id":X,"sha256":H,"data":…}` | Keep a program's bytes (base64), whose digest must be H, to be compared, or for its job's results to be read |
| `{"op":"results","id":X,"sha256":H,"result":R,"data":…}` | Read a job's results (base64 of the bytes IBM answered, whose digest must be R, at most 32 MiB) against the held program H they are of, in a forked process, within 60 s |
| `{"op":"figures","id":X,"sha256":F,"device":D,"data":…}` | Keep the figures IBM reports for device D, as `GET /backends/D/properties` answered them (base64, whose digest must be F, at most 8 MiB); the last 16 are kept |
| `{"op":"predict","id":X,"sha256":H,"figures":F,"device":D,"goal_device":G}` | Predict the held program H's outcomes, as the `outcomes` analyser does, under the held figures F of device D in place of the fake device's, in a forked process, within 60 s |
| `{"op":"rank","id":X,"sha256":H,"devices":{D:F,…},"device":G}` | Figure the held program H, built for device G, on each device D under its held figures F, from 1 to 6 of them: each sampler item, and each estimator PUB measured on the qubits its observables act on, compiled for D by Qiskit's preset pass manager at level 2 with a fixed seed, and the chance it runs with no error at all by the digital error model; and as built, on G, if G is one of them. In a forked process, within 120 s |
| `{"op":"compare","id":X,"before":H1,"after":H2,"device_before":D1,"device_after":D2,"goal_device":G}` | With `--slow` only: compare two held programs with each slow analyser |
| `{"op":"analyse","id":X,"sha256":H,"device":D,"goal_device":G,"known":[I…]}` | Read the program of digest H, built here and still held (the last 32 are held), with each fast analyser. `known` lists identities whose readings the host already has, which are not read again |
| `{"op":"ping","id":X}` | Answer at once |

## Answers

| Answer | Means |
|---|---|
| `{"kind":"ready","protocol":2,"worker_protocol":1,"python":…,"qiskit":…,"qiskit_ibm_runtime":…,"analysers":[{"name","version","limit"}…],"slow_analysers":[…],"threads":N,"import_ms":N,"root":…}` | The builder has imported Qiskit, `qiskit-ibm-runtime` and the analysers; `slow_analysers` is empty without `--slow` |
| `{"kind":"built","id":X,"entry":P,"device":D,"how":…,"took_ms":T,"ran_ms":T,"where":W,"programs":[…],"legacy":[…],"unknown_devices":[…],"warnings":[…],"printed":…,"printed_bytes":N}` | How the build ended: `held` (it asked for a result, at W), `ended`, `failed` (with `error` and the `frames` in the project), `too_long` or `killed` (with `why`), or, for an edit, `not_applied` (with `why`: the copy's file was not the one the edit was made on). An edited build's answer has `edit`: `{path, before, after}`, the file's digests. Each program has its `data` (base64 of the canonical JSON), `sha256`, `bytes`, `format`, `device`, `figures` (the fake used), `calibration_set` and `where`. `printed` is the last 2,000 characters the code printed |
| `{"kind":"program","id":X,"sha256":H,"identity":I,"role":…,"items":[…],"figures":…,"decoded_ms":T}` | The program read back: its identity, its kind (`sampler_v2` or `estimator_v2`) and each item's circuit |
| `{"kind":"reading","id":X,"sha256":H,"identity":I,"analyser":A,"version":V,"took_ms":T,"reading":R,"findings":[…]}` | What analyser A read. `failed` with why instead of a reading if it failed or overran its limit. Each finding has `kind`, `item`, `matters` and `says` |
| `{"kind":"analysed","id":X,"sha256":H,"identity":I}` | Every analyser has answered; `cached: true` if the identity was known and none was asked; `failed` if the program could not be read |
| `{"kind":"held","id":X,"sha256":H}` | The answer to `hold` |
| `{"kind":"results","id":X,"sha256":H,"result":R,"version":V,"took_ms":T,"items":[…],"says":…}` | What each item of a sampler program measured, decoded by `qiskit-ibm-runtime`'s own decoder and the sampler's post-processor, for its first parameter set: `shots`, `parameter_sets`, `clbits`, `outcomes` (how many were seen), `top` (the eight commonest, as bitstrings with bit 0 rightmost, and their shots) and `fidelity`, the Hellinger fidelity of the counted shares to the ideal outcomes. An item not read has `read: false` and `why`. `failed` with why instead of `items` if the results could not be read at all |
| `{"kind":"figures","id":X,"sha256":F,"device":D,"last_update_date":…,"qubits":N}` | The answer to `figures`: when IBM last updated them, and for how many qubits |
| `{"kind":"predicted","id":X,"sha256":H,"figures":F,"version":V,"took_ms":T,"identity":I,"reading":R}` | The `outcomes` reading of program H under figures F; its `figures` says `source: "reported"`, their digest and when IBM last updated them. `failed` with why instead of a reading if it could not be made |
| `{"kind":"ranked","id":X,"sha256":H,"version":V,"took_ms":T,"identity":I,"role":R,"device":G,"items":N,"ranked_items":M,"devices":{D:…},"as_built":…}` | The answer to `rank`: for each device, `log_chance`, the natural logarithm of the chance of no error, the mean over the first M items (at most 8), `chance`, and each item's `qubits`, `two_qubit_gates` and `length_ns`, and `unknown`, the operations with no reported figure; or `why` it is not figured. `as_built` is the same on G, compiled as the code compiled it, or null. `failed` with why instead if the program could not be ranked |
| `{"kind":"pair","id":X,"before":H1,"after":H2,"identity_before":I1,"identity_after":I2,"same_identity":B,"decoded_ms":T}` | The two programs read back, first in the answer to `compare` |
| `{"kind":"comparison","id":X,"before":H1,"after":H2,"analyser":A,"version":V,"took_ms":T,"reading":R,"evidence":{"strength","says",…},"findings":[…]}` | What slow analyser A found. `strength` is `proven`, `simulated`, `estimated` or `not shown`. `failed` with why if it failed or overran its limit |
| `{"kind":"compared","id":X,"before":H1,"after":H2}` | Every slow analyser has answered; `failed` if a program could not be read |
| `{"kind":"pong","id":X,"threads":N}` | The answer to `ping` |
| `{"kind":"refused","id":X,"why":…}` | A request that could not be understood or was not allowed, or a digest not held |
