"""The mirrored 20-qubit Ising circuit of IBM's tutorial "PEC with shaded lightcones", measured by the Sampler.

Ten Trotter steps of RX(π/4) on every qubit and RZZ(−π/2) between neighbours on a line, written as S† on both
and CZ; the steps undone, a barrier, and the steps again, so the second half undoes the first. The tutorial
measures X on qubit 6 and Z on qubit 13, whose ideal value is 1. Here qubit 6 is turned to |+⟩ before and back
after, so every qubit ideally reads 0, and X6 Z13 is (−1) to the sum of bits 6 and 13.
"""

import math

from qiskit import QuantumCircuit
from qiskit.transpiler import generate_preset_pass_manager
from qiskit_ibm_runtime import QiskitRuntimeService, Sampler

QUBITS, STEPS, ANGLE = 20, 10, math.pi / 4

steps = QuantumCircuit(QUBITS)
for _ in range(STEPS):
    steps.rx(ANGLE, range(QUBITS))
    for first in (1, 2):
        for q in range(first, QUBITS, 2):
            steps.sdg([q - 1, q])
            steps.cz(q - 1, q)

qc = QuantumCircuit(QUBITS)
qc.h(6)
qc.barrier()
qc.compose(steps.inverse(), inplace=True)
qc.barrier()
qc.compose(steps, inplace=True)
qc.barrier()
qc.h(6)
qc.measure_all()

backend = QiskitRuntimeService().backend("ibm_fez")
isa = generate_preset_pass_manager(backend=backend, optimization_level=1, seed_transpiler=7).run(qc)
job = Sampler(mode=backend).run([isa], shots=1000)
print(job.result())
