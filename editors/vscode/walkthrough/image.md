# QBuddy's sandbox

The sandbox is a Podman image of QBuddy's own: Python, Qiskit and QBuddy's analysers, from a base image pinned by its
digest and packages pinned by their hashes. Podman builds it in a few minutes, once, and again only when QBuddy's
image changes.

Your code runs in it with IBM replaced, so that QBuddy reads the exact program your code would send. Nothing that
runs there can reach the network.
