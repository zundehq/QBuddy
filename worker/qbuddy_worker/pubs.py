"""The developer's PUBs: what their code gave the client-side Sampler or Estimator, kept beside the program it made.

A program is what the Executor would send to IBM (envelope.py): the PUBs
already turned into boxed templates, samplexes and measurement bases by the
client. To choose a mitigation, QBuddy needs what came before that: each
circuit as compiled for the device, its observables, its parameter values,
and the shots or precision asked for, with the options the developer set.
From them, qiskit-ibm-runtime's own `prepare` makes the program the same code
would make with any other options, exactly as IBM would receive it
(mitigation/candidates.py), and the ideal values are computed exactly.

They are written down in the build, when `Sampler.run` or `Estimator.run` is
called, and travel with the program they made. They are never sent to IBM.
The format is QBuddy's own, version 1: canonical JSON with each circuit in
QPY, as base64.
"""

import base64
import io
import json

FORMAT = "qbuddy/pubs/v1"
MOST_BYTES = 32 * 1024 * 1024


class NotWritten(Exception):
    """Why PUBs could not be written down: said, never raised into the developer's code."""


def _circuit(circuit):
    from qiskit import qpy

    buffer = io.BytesIO()
    qpy.dump(circuit, buffer)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _circuit_back(text):
    from qiskit import qpy

    [circuit] = qpy.load(io.BytesIO(base64.b64decode(text)))
    return circuit


def _values(pub):
    import numpy

    values = pub.parameter_values.as_array(pub.circuit.parameters) if pub.circuit.num_parameters else \
        numpy.zeros(tuple(pub.parameter_values.shape) + (0,))
    values = numpy.asarray(values, dtype=float)
    return {"shape": list(values.shape), "data": values.reshape(-1).tolist()}


def _options(options):
    """The options the developer set, as they set them; the resilience level's defaults are not filled in."""
    try:
        return options.model_dump(mode="json", exclude_unset=True,
                                  exclude={"resilience": {"layer_noise_model"}})
    except Exception:  # options this version cannot write: left out, and the candidates start from IBM's defaults
        return None


# Optimisers whose loop a primitive may be called from, by where their code is: a program made in one is one of many
# evaluations, and IBM's table keeps the costly techniques for the last (decision 0024).
OPTIMISERS = {"/scipy/optimize/": "scipy.optimize", "/qiskit_algorithms/": "qiskit_algorithms",
              "/qiskit_machine_learning/": "qiskit_machine_learning", "/nlopt": "nlopt"}


def optimiser_on_the_stack():
    """The optimiser whose code is on the stack now, or None."""
    import traceback

    for frame in traceback.extract_stack():
        for part, name in OPTIMISERS.items():
            if part in frame.filename:
                return name
    return None


def written(primitive, pubs, options, precision=None, shots=None, optimiser=None):
    """The PUBs a primitive was given, coerced as it coerces them, as bytes. Raises NotWritten."""
    from qiskit.primitives.containers.estimator_pub import EstimatorPub
    from qiskit.primitives.containers.sampler_pub import SamplerPub

    listed = []
    try:
        for pub in pubs:
            if primitive == "estimator":
                pub = EstimatorPub.coerce(pub, precision)
                listed.append({"circuit": _circuit(pub.circuit), "observables": {
                    "shape": list(pub.observables.shape), "terms": pub.observables.tolist()},
                    "values": _values(pub), "precision": pub.precision})
            else:
                pub = SamplerPub.coerce(pub, shots)
                listed.append({"circuit": _circuit(pub.circuit), "values": _values(pub), "shots": pub.shots})
    except Exception as error:
        raise NotWritten(f"{type(error).__name__}: {str(error)[:200]}") from None
    if not listed:
        raise NotWritten("no PUBs")
    data = json.dumps({"format": FORMAT, "primitive": primitive, "precision": precision, "shots": shots,
                       "options": _options(options), "optimiser": optimiser, "pubs": listed},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")
    if len(data) > MOST_BYTES:
        raise NotWritten(f"{len(data)} bytes, more than {MOST_BYTES}")
    return data


class Pubs:
    """PUBs read back: `primitive`, `pubs` (coerced), `options` (as the developer set them), `precision`, `shots`."""

    def __init__(self, data):
        import numpy
        from qiskit.primitives.containers.estimator_pub import EstimatorPub
        from qiskit.primitives.containers.observables_array import ObservablesArray
        from qiskit.primitives.containers.sampler_pub import SamplerPub

        said = json.loads(data)
        if said.get("format") != FORMAT:
            raise ValueError(f"PUBs in the format {said.get('format')!r}, which this module does not read")
        self.primitive = said["primitive"]
        self.options = said.get("options")
        self.precision = said.get("precision")
        self.shots = said.get("shots")
        self.optimiser = said.get("optimiser")
        self.pubs = []
        for pub in said["pubs"]:
            circuit = _circuit_back(pub["circuit"])
            values = numpy.asarray(pub["values"]["data"], dtype=float).reshape(pub["values"]["shape"])
            values = values if circuit.num_parameters else None
            if self.primitive == "estimator":
                observables = ObservablesArray(pub["observables"]["terms"]).reshape(pub["observables"]["shape"])
                self.pubs.append(EstimatorPub.coerce((circuit, observables, values, pub["precision"])))
            else:
                self.pubs.append(SamplerPub.coerce((circuit, values, pub["shots"])))


def read(data):
    return Pubs(data)
