# Lesson 2: superposition on three qubits.
# (A beginner's slip: the circuit is sent as written, without compiling it for the device.)
from qiskit import QuantumCircuit
from qiskit_ibm_runtime import QiskitRuntimeService, SamplerV2 as Sampler

service = QiskitRuntimeService()
backend = service.least_busy(operational=True, simulator=False)

qc = QuantumCircuit(3)
qc.h([0, 1, 2])
qc.measure_all()

result = Sampler(mode=backend).run([qc], shots=1000).result()
print(result[0].data.meas.get_counts())
