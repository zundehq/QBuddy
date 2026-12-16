from qiskit import QuantumCircuit
from qiskit.transpiler import generate_preset_pass_manager
from qiskit_ibm_runtime import QiskitRuntimeService, Sampler

backend = QiskitRuntimeService().backend("ibm_fez")
qc = QuantumCircuit(5)
qc.h(0)
for q in range(4):
    qc.cx(q, q + 1)
qc.measure_all()
isa = generate_preset_pass_manager(backend=backend, optimization_level=1, seed_transpiler=7).run(qc)
job = Sampler(mode=backend).run([isa], shots=1000)
print(job.result())
