"""What the worker reads in one file. Each function takes the file's bytes and returns a reading: a dict that JSON can hold.

A reading never raises for a file that is wrong: a file that does not parse
is a reading that says so, with where.
"""

import ast
import io
import json
import warnings

# An IPython line that is not Python: a magic (`%time`, `%%writefile`), a
# shell command (`!pip install`), or help (`x?`). They are blanked before a
# cell is parsed, so that a notebook reads as its Python.
_NOT_PYTHON_STARTS = ("%", "!")


def reading_for(path, data):
    """The reading for a file, by its name."""
    lowered = path.lower()
    if lowered.endswith(".py"):
        return read_python(data)
    if lowered.endswith(".ipynb"):
        return read_notebook(data)
    if lowered.endswith(".qpy"):
        return read_qpy(data)
    return {"type": "file"}


def _syntax_error(error):
    return {"line": error.lineno, "column": error.offset, "message": error.msg}


def read_python(data):
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        return {"type": "python", "parses": False, "message": f"not UTF-8 at byte {error.start}"}
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ast.parse(text)
    except SyntaxError as error:
        return {"type": "python", "parses": False} | _syntax_error(error)
    except ValueError as error:  # a null byte
        return {"type": "python", "parses": False, "message": str(error)}
    return {"type": "python", "parses": True}


def _cell_python(source):
    lines = source.split("\n")
    kept = []
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith(_NOT_PYTHON_STARTS) or (stripped.endswith("?") and not stripped.startswith("#")):
            kept.append("")
        else:
            kept.append(line)
    return "\n".join(kept)


def read_notebook(data):
    try:
        notebook = json.loads(data)
        cells = notebook["cells"]
        if not isinstance(cells, list):
            raise TypeError("cells is not a list")
    except (ValueError, KeyError, TypeError) as error:
        return {"type": "notebook", "readable": False, "message": str(error)[:200]}
    code_cells = 0
    for index, cell in enumerate(cells):
        if not isinstance(cell, dict) or cell.get("cell_type") != "code":
            continue
        code_cells += 1
        source = cell.get("source", "")
        if isinstance(source, list):
            source = "".join(part for part in source if isinstance(part, str))
        if not isinstance(source, str):
            return {"type": "notebook", "readable": False, "message": f"cell {index} has no text"}
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                # A notebook allows `await` outside a function; so does this.
                compile(_cell_python(source), f"<cell {index}>", "exec",
                        flags=ast.PyCF_ONLY_AST | ast.PyCF_ALLOW_TOP_LEVEL_AWAIT, dont_inherit=True)
        except SyntaxError as error:
            return {"type": "notebook", "readable": True, "code_cells": code_cells, "parses": False,
                    "cell": index} | _syntax_error(error)
        except ValueError as error:
            return {"type": "notebook", "readable": True, "code_cells": code_cells, "parses": False,
                    "cell": index, "message": str(error)}
    return {"type": "notebook", "readable": True, "code_cells": code_cells, "parses": True}


def _two_qubit_gates(circuit):
    return sum(1 for item in circuit.data
               if item.operation.num_qubits == 2 and item.operation.name not in ("barrier", "measure"))


def read_qpy(data):
    """Each circuit in a QPY file: its qubits, size, depth, two-qubit gates and the gates it uses."""
    from qiskit import qpy

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            programs = qpy.load(io.BytesIO(data))
    except Exception as error:  # QPY raises many kinds; each is a file that cannot be read
        return {"type": "qpy", "readable": False, "message": f"{type(error).__name__}: {str(error)[:200]}"}
    circuits = []
    for program in programs:
        if not hasattr(program, "data"):
            circuits.append({"kind": type(program).__name__})
            continue
        circuits.append({
            "name": program.name,
            "qubits": program.num_qubits,
            "clbits": program.num_clbits,
            "size": program.size(),
            "depth": program.depth(),
            "two_qubit_gates": _two_qubit_gates(program),
            "gates": dict(sorted(program.count_ops().items())),
        })
    return {"type": "qpy", "readable": True, "circuits": circuits}
