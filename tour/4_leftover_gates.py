# Lesson 4: entangle two qubits and measure them.
# (Qubit 2 was used in an earlier version of the exercise and never removed.)
from qiskit import QuantumCircuit
from qiskit.transpiler import generate_preset_pass_manager
from qiskit_ibm_runtime import QiskitRuntimeService, SamplerV2 as Sampler

service = QiskitRuntimeService()
backend = service.least_busy(operational=True, simulator=False)

qc = QuantumCircuit(3, 2)
qc.h(0)
qc.cx(0, 1)
qc.ry(0.7, 2)
qc.rx(0.2, 2)
qc.rz(0.3, 2)
qc.h(2)
qc.measure([0, 1], [0, 1])

isa = generate_preset_pass_manager(backend=backend, optimization_level=1, seed_transpiler=3).run(qc)
result = Sampler(mode=backend).run([isa], shots=2000).result()
print(result[0].data.c.get_counts())
