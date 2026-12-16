"""What the program builder stands in for while the developer's code runs: everything that would reach IBM, and drawing.

Put in place in a build's own process, just before the developer's code
runs, and never in the builder's parent:

- **QiskitRuntimeService.** Nothing reaches IBM from QBuddy's sandbox, and no
  token is read or kept. A service is made without an account; asked for a
  device, it gives qiskit-ibm-runtime's fake of that device, whose figures are
  a snapshot that ships with the package.
- **Executor.run,** which qiskit-ibm-runtime's `Sampler` and `Estimator` also
  run through. The program is written down as the Executor would send it, and
  a held job is returned: the developer's code goes on until it asks for a
  result, and the build stops there.
- **The server-side Sampler and Estimator** (`qiskit_ibm_runtime.server_side`),
  deprecated since qiskit-ibm-runtime 0.50.0. In 0.52.1 the names `Sampler`,
  `SamplerV2`, `Estimator` and `EstimatorV2` at the package's top are the
  Executor's; the server-side ones are imported from `server_side`. Their use
  is written down, and a held job returned. Their programs are not read.
- **QuantumCircuit.draw,** which needs libraries the image does not hold for
  some of its outputs. It draws nothing.

The client-side Sampler's and Estimator's `run` are wrapped, not stood in
for: what each was given is written down (pubs.py), then it runs as it
would, and the program it makes carries those PUBs. A failure to write them
down is said with the program, and never stops the developer's code.
"""

import os
import sys
import traceback


class Held(BaseException):
    """A job's result was asked for. A BaseException, so that `except Exception` in the developer's code lets it by."""


class HeldJob:
    """What a submission returns in a build: a job that never runs, whose result ends the build."""

    def __init__(self, number):
        self._number = number

    def job_id(self):
        return f"qbuddy-held-{self._number}"

    def status(self):
        return "HELD BY QBUDDY"

    def done(self):
        return False

    def running(self):
        return False

    def in_final_state(self):
        return False

    def cancel(self):
        return None

    def result(self, *args, **kwargs):
        raise Held(f"the result of {self.job_id()} was asked for")

    def __getattr__(self, name):
        raise Held(f"{name} of {self.job_id()} was asked for")


class Build:
    """What one build writes down: programs, uses of the server-side primitives, and where each was made."""

    def __init__(self, root, device):
        self.root = os.path.realpath(root)
        self.device = device
        self.programs = []
        self.legacy = []
        self.unknown_devices = []
        self.given = None  # the PUBs a client-side primitive is making a program from, written down (pubs.py)

    def where(self):
        """The innermost place in the developer's project on the stack: 'path:line', or a notebook's cell."""
        for frame in reversed(traceback.extract_stack()):
            place = here(self.root, frame.filename, frame.lineno)
            if place is not None:
                return place
        return None


def here(root, filename, line):
    if "#cell=" in filename:
        path, cell = filename.split("#cell=", 1)
        if path.startswith(root + os.sep):
            return f"{os.path.relpath(path, root)}, cell {cell}, line {line}"
        return None
    if filename.startswith(root + os.sep):
        return f"{os.path.relpath(filename, root)}:{line}"
    return None


def _fake_class(device):
    """The fake of a device named as IBM names it (`ibm_fez`), or None."""
    from qiskit_ibm_runtime import fake_provider

    if not isinstance(device, str) or not device.startswith("ibm_"):
        return None
    wanted = {"fake" + device[4:].replace("_", ""), "fake" + device[4:].replace("_", "") + "v2"}
    for name in dir(fake_provider):
        if name.lower() in wanted:
            return getattr(fake_provider, name)
    return None


def device_name(backend):
    """The device a backend stands for, as IBM names it: `fake_fez` is `ibm_fez`."""
    name = getattr(backend, "name", None)
    if callable(name):
        name = name()
    if isinstance(name, str) and name.startswith("fake_"):
        return "ibm_" + name[len("fake_"):]
    return name


def fake_of(device):
    found = _fake_class(device)
    return None if found is None else found()


def reported_target(device, properties):
    """The device's target with the figures IBM reports for it: PROPERTIES, as `GET /backends/NAME/properties`
    answers, decoded as qiskit-ibm-runtime decodes them, over the configuration of the device's fake (its qubits,
    couplings and gates). None if there is no fake of the device."""
    import copy

    from qiskit_ibm_runtime.models import BackendConfiguration
    from qiskit_ibm_runtime.utils.backend_converter import convert_to_target
    from qiskit_ibm_runtime.utils.backend_decoder import properties_from_server_data

    fake = fake_of(device)
    if fake is None:
        return None
    fake._get_conf_dict_from_json()
    configuration = BackendConfiguration.from_dict(fake._conf_dict)
    decoded = properties_from_server_data(copy.deepcopy(properties), use_fractional_gates=None)
    return convert_to_target(configuration=configuration, properties=decoded, include_control_flow=True,
                             include_fractional_gates=True)


def put_in_place(build):
    """Puts every stand-in in place, for this process only."""
    import qiskit_ibm_runtime as runtime
    from qiskit import QuantumCircuit
    from qiskit_ibm_runtime import server_side
    from qiskit_ibm_runtime.executor import executor as executor_module
    from qiskit_ibm_runtime.quantum_program.params_converters import QUANTUM_PROGRAM_PARAMS_CONVERTERS

    from . import envelope

    # The service: no account, no network, and the device's fake.
    service = runtime.QiskitRuntimeService

    def __init__(self, *args, **kwargs):
        self._qbuddy = True

    def backend(self, name=None, *args, calibration_id=None, **kwargs):
        wanted = name or build.device
        fake = fake_of(wanted)
        if fake is None:
            build.unknown_devices.append({"device": wanted, "where": build.where()})
            raise runtime.IBMError(f"QBuddy has no figures for a device named {wanted!r}")
        if calibration_id is not None:
            # The developer's calibration set: the real backend keeps it, and every job made for it carries it.
            # The figures are still the fake device's, not that calibration's.
            fake.calibration_id = calibration_id
        return fake

    def backends(self, name=None, *args, calibration_id=None, **kwargs):
        return [backend(self, name, calibration_id=calibration_id)]

    def least_busy(self, *args, **kwargs):
        return backend(self, None)

    def nothing(*args, **kwargs):
        return None

    def no_account(*args, **kwargs):
        return {}

    service.__init__ = __init__
    service.backend = backend
    service.backends = backends
    service.least_busy = least_busy
    service.active_account = no_account
    service.save_account = staticmethod(nothing)
    service.saved_accounts = staticmethod(no_account)
    service.delete_account = staticmethod(nothing)

    # The Executor, which Sampler and Estimator run through.
    def run(self, program, dry_run=False):
        if not isinstance(program, runtime.QuantumProgram):
            program = runtime.QuantumProgram.from_(program)
        version = self._SCHEMA_VERSION
        converter = QUANTUM_PROGRAM_PARAMS_CONVERTERS[version]
        inputs = converter.encoder(program, self.options).model_dump(mode="json")
        data = envelope.canonical(inputs)
        backend = self._backend
        options = self.options
        most = getattr(options, "max_execution_time", None) or getattr(
            getattr(options, "environment", None), "max_execution_time", None)
        build.programs.append({
            "format": envelope.format_name(version),
            "client": f"qiskit-ibm-runtime {runtime.__version__}",
            "device": device_name(backend),
            "figures": f"{type(backend).__name__}, from qiskit-ibm-runtime {runtime.__version__}",
            "calibration_set": getattr(backend, "calibration_id", None),
            "max_execution_time": most,
            "dry_run": bool(dry_run),
            "where": build.where(),
            "data": data,
            "pubs": build.given,
        })
        build.given = None
        return HeldJob(len(build.programs) + len(build.legacy))

    executor_module.Executor.run = run

    # The client-side primitives: what each is given is written down, for the program it makes.
    from qiskit_ibm_runtime.executor_estimator import estimator as estimator_module
    from qiskit_ibm_runtime.executor_sampler import sampler as sampler_module

    from . import pubs as pubs_module

    def given(primitive, original):
        def run(self, pubs, *args, **kwargs):
            pubs = list(pubs) if not isinstance(pubs, (str, bytes)) else pubs
            try:
                build.given = {"data": pubs_module.written(primitive, pubs, self.options,
                                                           precision=kwargs.get("precision"),
                                                           shots=kwargs.get("shots"),
                                                           optimiser=pubs_module.optimiser_on_the_stack())}
            except pubs_module.NotWritten as error:
                build.given = {"why": str(error)}
            except Exception as error:  # nothing in writing them down may stop the developer's code
                build.given = {"why": f"{type(error).__name__}: {str(error)[:200]}"}
            try:
                return original(self, pubs, *args, **kwargs)
            finally:
                build.given = None
        return run

    estimator_module.Estimator.run = given("estimator", estimator_module.Estimator.run)
    sampler_module.Sampler.run = given("sampler", sampler_module.Sampler.run)

    # The server-side primitives: written down, held, not read.
    def legacy(name):
        def run(self, pubs, *args, **kwargs):
            try:
                count = len(pubs)
            except TypeError:
                count = None
            build.legacy.append({"primitive": name, "pubs": count, "where": build.where()})
            return HeldJob(len(build.programs) + len(build.legacy))
        return run

    server_side.SamplerV2.run = legacy("server_side.SamplerV2")
    server_side.EstimatorV2.run = legacy("server_side.EstimatorV2")

    # Drawing.
    def draw(self, *args, **kwargs):
        return None

    QuantumCircuit.draw = draw


def stack_in_project(root, error):
    """The frames of an exception's traceback that are in the developer's project, innermost last."""
    root = os.path.realpath(root)
    frames = []
    for frame in traceback.extract_tb(error.__traceback__):
        place = here(root, frame.filename, frame.lineno)
        if place is not None:
            frames.append(place)
    return frames


def notebook_cells(text):
    """The code of each code cell of a notebook, as (index, Python), with IPython's own lines blanked."""
    import json

    from .readings import _cell_python

    notebook = json.loads(text)
    for index, cell in enumerate(notebook.get("cells", [])):
        if not isinstance(cell, dict) or cell.get("cell_type") != "code":
            continue
        source = cell.get("source", "")
        if isinstance(source, list):
            source = "".join(part for part in source if isinstance(part, str))
        yield index, _cell_python(source)


def run_entry(full):
    """Runs one file of the developer's as `python FILE` would, or a notebook's code cells in order."""
    import runpy

    folder = os.path.dirname(full)
    os.chdir(folder)
    sys.path.insert(0, folder)
    sys.argv = [full]
    if not full.endswith(".ipynb"):
        runpy.run_path(full, run_name="__main__")
        return
    import ast
    import asyncio
    import builtins
    import inspect

    builtins.display = lambda *args, **kwargs: None
    namespace = {"__name__": "__main__", "__file__": full}
    with open(full, encoding="utf-8") as file:
        cells = list(notebook_cells(file.read()))
    for index, source in cells:
        code = compile(source, f"{full}#cell={index}", "exec",
                       flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT, dont_inherit=True)
        if code.co_flags & inspect.CO_COROUTINE:
            asyncio.run(eval(code, namespace))
        else:
            exec(code, namespace)
