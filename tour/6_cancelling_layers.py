# Lesson 6: a layered circuit, compiled with the least optimisation.
from qiskit import QuantumCircuit
from qiskit.transpiler import generate_preset_pass_manager
from qiskit_ibm_runtime import QiskitRuntimeService, SamplerV2 as Sampler

service = QiskitRuntimeService()
backend = service.least_busy(operational=True, simulator=False)

qc = QuantumCircuit(4)
for q in range(4):
    qc.ry(0.3 + 0.2 * q, q)
for layer in range(3):
    for q in range(3):
        qc.cx(q, q + 1)
    for q in reversed(range(3)):
        qc.cx(q, q + 1)
qc.measure_all()

isa = generate_preset_pass_manager(backend=backend, optimization_level=0, seed_transpiler=13).run(qc)
result = Sampler(mode=backend).run([isa], shots=2000).result()
print(result[0].data.meas.get_counts())
