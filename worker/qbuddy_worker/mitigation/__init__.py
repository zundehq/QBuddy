"""Choosing error mitigation and the calibration set for a program, from its problem and its circuit (decision 0024).

- reading.py: what the choice depends on, read from the program and the PUBs it was made from;
- catalogue.py, techniques.json, calibrations.json: IBM's decision table and calibration sets, as data, each with
  its source and expiry;
- table.py: the table run on the readings, without the model;
- candidates.py: the programs the client would make with other options, and their QPU time;
- trial.py: a program run as IBM would run it, on a simulator with the device's reported noise, and read by the
  client's own post-processing.
"""
